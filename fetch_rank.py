import csv
import json
import time
import os
from base64 import b64encode
from hashlib import sha1
import re

import httpx
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

# ================= 配置 =================
CSV_FILE = "rank_top10.csv"
TARGET_CSV_FILE = "target_song.csv"
TARGET_MID = "000Tr7g14TfdUK"   # 你要单独跟踪的歌曲 mid

# ================= 签名算法 =================
PART_1_INDEXES = [23, 14, 6, 36, 16, 7, 19]
PART_2_INDEXES = [16, 1, 32, 12, 19, 27, 8, 5]
SCRAMBLE_VALUES = [89, 39, 179, 150, 218, 82, 58, 252, 177, 52, 186, 123, 120, 64, 242, 133, 143, 161, 121, 179]

def zzc_sign(payload: str | bytes) -> str:
    payload_bytes = payload.encode("utf-8") if isinstance(payload, str) else bytes(payload)
    hash_hex = sha1(payload_bytes).hexdigest().upper()
    part1 = "".join(hash_hex[i] for i in PART_1_INDEXES)
    part2 = "".join(hash_hex[i] for i in PART_2_INDEXES)
    part3 = bytearray(20)
    for i, v in enumerate(SCRAMBLE_VALUES):
        value = v ^ int(hash_hex[i * 2: i * 2 + 2], 16)
        part3[i] = value
    b64_part = re.sub(rb"[\\/+=]", b"", b64encode(part3)).decode("utf-8")
    return f"zzc{part1}{b64_part}{part2}".lower()

# ================= ag-1 加密（占位，需替换） =================
def encrypt_ag1(plaintext: str) -> bytes:
    raise NotImplementedError("请替换为真实的 ag-1 加密实现")

# ================= 请求封装 =================
COMMON_PARAMS = {
    "g_tk": 5381, "uin": "", "format": "json",
    "inCharset": "utf-8", "outCharset": "utf-8",
    "notice": 0, "platform": "h5", "needNewCode": 1,
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                  "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
                  "Mobile/15E148 Safari/604.1",
    "Referer": "https://y.qq.com/",
    "Content-Type": "application/octet-stream",
}

def post_musics(url: str, payload_dict: dict, encrypt_body: bool = True) -> dict:
    payload_str = json.dumps(payload_dict, separators=(',', ':'))
    sign = zzc_sign(payload_str)
    params = {
        "_webcgikey": payload_dict.get("req_0", {}).get("method", ""),
        "_": int(time.time() * 1000),
        "sign": sign,
    }
    if encrypt_body:
        body = encrypt_ag1(payload_str)
    else:
        body = payload_str.encode("utf-8")
    resp = httpx.post(url, params=params, content=body, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    return resp.json()

# ================= 榜单前十 =================
def fetch_rank_top10() -> list[dict]:
    print("正在获取榜单前十...")
    payload = {
        "comm": COMMON_PARAMS,
        "req_0": {
            "module": "music.actCenter.PopularSong2026Svr",
            "method": "GetRankList",
            "param": {"issue": 1, "type": 4, "beginPos": 0, "pageSize": 300},
        },
    }
    data = post_musics("https://u6.y.qq.com/cgi-bin/musics.fcg", payload)
    if data.get("code") == 500001:
        raise Exception("榜单接口返回 500001，签名/加密/参数可能有问题")
    song_list = data.get("req_0", {}).get("data", {}).get("list", [])
    if not song_list:
        raise Exception(f"榜单接口返回为空: {json.dumps(data, ensure_ascii=False)[:500]}")
    top10 = [item for item in song_list if item.get("rank", 999) <= 10]
    top10.sort(key=lambda x: x["rank"])
    if not top10:
        raise Exception("未能提取到前十名")
    print(f"获取到前十名，共 {len(top10)} 首")
    return top10

# ================= 批量查详情（复用于前十和指定歌曲） =================
def fetch_track_details(mids: list[str]) -> dict[str, dict]:
    print(f"正在查询 {len(mids)} 首歌曲详情...")
    payload = {
        "comm": COMMON_PARAMS,
        "req_0": {
            "module": "music.trackInfo.UniformRuleCtrl",
            "method": "GetTrackInfo",
            "param": {"types": [0] * len(mids), "mids": mids},
        },
    }
    data = post_musics("https://shu6.y.qq.com/cgi-bin/musics.fcg", payload)
    if data.get("code") == 500001:
        raise Exception("详情接口返回 500001，签名/加密/参数可能有问题")
    tracks = data.get("req_0", {}).get("data", {}).get("tracks", [])
    if not tracks:
        raise Exception(f"详情接口返回为空: {json.dumps(data, ensure_ascii=False)[:500]}")
    result = {}
    for track in tracks:
        mid = track.get("mid", "")
        name = track.get("name") or track.get("title") or ""
        singers = track.get("singer", [])
        singer_names = "、".join(s.get("name", "") for s in singers)
        result[mid] = {"name": name, "singer": singer_names}
    print(f"成功解析 {len(result)} 首")
    return result

# ================= 写前十 CSV =================
def save_to_csv(rank_items: list[dict], detail_map: dict[str, dict]):
    fieldnames = ["排名", "歌曲名", "歌手", "Power指数", "songID"]
    with open(CSV_FILE, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in rank_items:
            mid = item.get("songID", "")
            detail = detail_map.get(mid, {})
            writer.writerow({
                "排名": item.get("rank", ""),
                "歌曲名": detail.get("name", "未查询到"),
                "歌手": detail.get("singer", "未查询到"),
                "Power指数": item.get("power", ""),
                "songID": mid,
            })
    print(f"已保存到 {CSV_FILE}")

# ================= 新增：写指定歌曲 CSV =================
def save_target_song_csv(song_data: dict | None, detail: dict | None):
    """
    song_data: 榜单里该歌曲的条目（含 rank, power, songID），若不在榜单则为 None
    detail:    GetTrackInfo 返回的歌名/歌手，若查不到则为 None
    """
    fieldnames = ["时间", "排名", "Power指数", "歌曲名", "歌手", "songID", "是否在榜"]
    now_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())

    file_exists = os.path.exists(TARGET_CSV_FILE)
    with open(TARGET_CSV_FILE, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow({
            "时间": now_str,
            "排名": song_data.get("rank", "") if song_data else "",
            "Power指数": song_data.get("power", "") if song_data else "",
            "歌曲名": detail.get("name", "未查询到") if detail else "未查询到",
            "歌手": detail.get("singer", "未查询到") if detail else "未查询到",
            "songID": TARGET_MID,
            "是否在榜": "是" if song_data else "否",
        })
    print(f"指定歌曲数据已追加到 {TARGET_CSV_FILE}")

def fetch_target_song(rank_items: list[dict]) -> dict | None:
    """从前十数据里找目标歌曲；如果目标不在前十，需要单独查榜单全量"""
    for item in rank_items:
        if item.get("songID") == TARGET_MID:
            return item
    return None

# ================= 主流程 =================
def main():
    try:
        # 1. 榜单前十 + 详情
        top10 = fetch_rank_top10()
        mids = [item["songID"] for item in top10 if item.get("songID")]
        detail_map = fetch_track_details(mids)
        save_to_csv(top10, detail_map)

        # 2. 指定歌曲：先从榜单全量找它的排名
        #    注意：fetch_rank_top10 只返回前十，若目标不在前十，需要额外请求全量列表
        #    这里复用同一个榜单接口，但取全量 list 来查找目标
        target_song = fetch_target_song_from_full_list()
        target_detail = fetch_track_details([TARGET_MID]).get(TARGET_MID)
        save_target_song_csv(target_song, target_detail)

    except Exception as e:
        print(f"执行失败: {e}")
        raise

def fetch_target_song_from_full_list() -> dict | None:
    """请求榜单全量列表，查找目标歌曲的排名和 Power"""
    print("正在全量榜单中查找指定歌曲...")
    payload = {
        "comm": COMMON_PARAMS,
        "req_0": {
            "module": "music.actCenter.PopularSong2026Svr",
            "method": "GetRankList",
            "param": {"issue": 1, "type": 4, "beginPos": 0, "pageSize": 300},
        },
    }
    data = post_musics("https://u6.y.qq.com/cgi-bin/musics.fcg", payload)
    if data.get("code") == 500001:
        raise Exception("榜单接口返回 500001")
    song_list = data.get("req_0", {}).get("data", {}).get("list", [])
    for item in song_list:
        if item.get("songID") == TARGET_MID:
            print(f"找到指定歌曲：排名 {item.get('rank')}，Power {item.get('power')}")
            return item
    print("指定歌曲不在本期榜单中")
    return None

if __name__ == "__main__":
    main()
