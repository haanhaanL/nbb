import csv
import json
import time
import os
from base64 import b64encode
from hashlib import sha1
from datetime import datetime, timezone, timedelta
import re

import httpx

# ================= 配置 =================
CSV_FILE = "rank_top10.csv"
TARGET_CSV_FILE = "target_song.csv"
TARGET_MID = "000Tr7g14TfdUK"

BJ_TZ = timezone(timedelta(hours=8))

RANK_MODULE = "music.activeCenter.BQJStarRankSvr"
RANK_PARAM = {
    "issue": "billboard-1",
    "extraID": "Yl3yl.Z1twxmk",
    "month": "2026-12",
}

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
    "Content-Type": "application/x-www-form-urlencoded",
}


def post_musics(url: str, payload_dict: dict) -> dict:
    payload_str = json.dumps(payload_dict, separators=(',', ':'))
    sign = zzc_sign(payload_str)
    params = {
        "_webcgikey": payload_dict.get("req_0", {}).get("method", ""),
        "_": int(time.time() * 1000),
        "sign": sign,
    }
    resp = httpx.post(url, params=params, data=payload_str, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    return resp.json()


def bj_now_str() -> str:
    return datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")


# ================= 读取历史最后一次 Power =================
def load_last_power_map(csv_file: str, key_field: str) -> dict[str, int]:
    """
    读取已有 CSV，返回 {key: 最后一次出现的 power}。
    用于计算前十的“与上一组数据作差”。
    """
    if not os.path.exists(csv_file):
        return {}
    last_power = {}
    with open(csv_file, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            key = row.get(key_field, "")
            power_str = row.get("Power指数", "")
            if key and power_str not in ("", None):
                try:
                    last_power[key] = int(power_str)
                except ValueError:
                    continue
    return last_power


def load_last_target_power(csv_file: str) -> int | None:
    """读取 target CSV 最后一行有效的 Power 值"""
    if not os.path.exists(csv_file):
        return None
    last_power = None
    with open(csv_file, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            power_str = row.get("Power指数", "")
            if power_str not in ("", None):
                try:
                    last_power = int(power_str)
                except ValueError:
                    continue
    return last_power


# ================= 第一步：获取榜单 rankList =================
def fetch_rank_list() -> list[dict]:
    print("正在获取榜单数据...")
    payload = {
        "comm": COMMON_PARAMS,
        "req_0": {
            "module": RANK_MODULE,
            "method": "GetRankList",
            "param": RANK_PARAM,
        },
    }
    data = post_musics("https://u6.y.qq.com/cgi-bin/musics.fcg", payload)
    if data.get("code") == 500001:
        raise Exception("榜单接口返回 500001，签名或参数可能有问题")

    rank_list = data.get("req_0", {}).get("data", {}).get("rankList", [])
    if not rank_list:
        raise Exception(f"榜单接口未返回 rankList: {json.dumps(data, ensure_ascii=False)[:500]}")
    print(f"获取到榜单数据，共 {len(rank_list)} 首")
    return rank_list


# ================= 第二步：批量查详情 =================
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
        raise Exception("详情接口返回 500001，签名或参数可能有问题")

    tracks = data.get("req_0", {}).get("data", {}).get("tracks", [])
    if not tracks:
        raise Exception(f"详情接口未返回 tracks: {json.dumps(data, ensure_ascii=False)[:500]}")

    result = {}
    for track in tracks:
        mid = track.get("mid", "")
        name = track.get("name") or track.get("title") or ""
        singers = track.get("singer", [])
        singer_names = "、".join(s.get("name", "") for s in singers)
        result[mid] = {"name": name, "singer": singer_names}
    print(f"成功解析 {len(result)} 首歌曲详情")
    return result


# ================= 第三步：追加写前十 CSV（带涨幅） =================
def save_top10_csv(top10: list[dict], detail_map: dict[str, dict], last_power_map: dict[str, int]):
    fieldnames = ["时间", "排名", "歌曲名", "歌手", "Power指数", "涨幅", "songID"]
    now_str = bj_now_str()

    file_exists = os.path.exists(CSV_FILE)
    with open(CSV_FILE, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        for item in top10:
            mid = item.get("songID", "")
            detail = detail_map.get(mid, {})
            power = item.get("power", "")
            growth = ""
            if mid in last_power_map and power not in ("", None):
                try:
                    growth = int(power) - last_power_map[mid]
                except (ValueError, TypeError):
                    growth = ""
            writer.writerow({
                "时间": now_str,
                "排名": item.get("rank", ""),
                "歌曲名": detail.get("name", "未查询到"),
                "歌手": detail.get("singer", "未查询到"),
                "Power指数": power,
                "涨幅": growth,
                "songID": mid,
            })
    print(f"前十数据已追加到 {CSV_FILE}（时间：{now_str} 北京时间）")


# ================= 第四步：追加写指定歌曲 CSV（带涨幅） =================
def save_target_csv(song_data: dict | None, detail: dict | None, last_target_power: int | None):
    fieldnames = ["时间", "排名", "Power指数", "涨幅", "歌曲名", "歌手", "songID", "是否在榜"]
    now_str = bj_now_str()

    power = song_data.get("power", "") if song_data else ""
    growth = ""
    if last_target_power is not None and power not in ("", None):
        try:
            growth = int(power) - last_target_power
        except (ValueError, TypeError):
            growth = ""

    file_exists = os.path.exists(TARGET_CSV_FILE)
    with open(TARGET_CSV_FILE, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not file_exists:
            writer.writeheader()
        writer.writerow({
            "时间": now_str,
            "排名": song_data.get("rank", "") if song_data else "",
            "Power指数": power,
            "涨幅": growth,
            "歌曲名": detail.get("name", "未查询到") if detail else "未查询到",
            "歌手": detail.get("singer", "未查询到") if detail else "未查询到",
            "songID": TARGET_MID,
            "是否在榜": "是" if song_data else "否",
        })
    print(f"指定歌曲数据已追加到 {TARGET_CSV_FILE}（时间：{now_str} 北京时间）")


# ================= 主流程 =================
def main():
    try:
        # 先读历史，用于算涨幅
        last_power_map = load_last_power_map(CSV_FILE, "songID")
        last_target_power = load_last_target_power(TARGET_CSV_FILE)

        rank_list = fetch_rank_list()

        top10 = [item for item in rank_list if item.get("rank", 999) <= 10]
        top10.sort(key=lambda x: x["rank"])
        if not top10:
            raise Exception("未能从 rankList 中提取到前十名")

        top10_mids = [item["songID"] for item in top10]
        top10_details = fetch_track_details(top10_mids)
        save_top10_csv(top10, top10_details, last_power_map)

        target_song = None
        for item in rank_list:
            if item.get("songID") == TARGET_MID:
                target_song = item
                print(f"找到指定歌曲：排名 {item.get('rank')}，Power {item.get('power')}")
                break
        if target_song is None:
            print(f"指定歌曲 {TARGET_MID} 不在本期榜单中")

        target_detail = fetch_track_details([TARGET_MID]).get(TARGET_MID)
        save_target_csv(target_song, target_detail, last_target_power)

    except Exception as e:
        print(f"执行失败: {e}")
        raise


if __name__ == "__main__":
    main()
