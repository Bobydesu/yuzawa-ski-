"""湯沢スキー場ボード: 1時間ごとに data.json を更新する。
- 天気/積雪(モデル値): Open-Meteo (APIキー不要)
- 実測の積雪/コース/リフト券: 公式サイトの本文を取得し、Claude(Haiku)で項目を抽出
- 混雑: 曜日・祝日・時期・天気からの推定(実測ではありません)
"""
import json, os, re, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

import jpholiday

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "data.json")
JST = ZoneInfo("Asia/Tokyo")
MODEL = "claude-haiku-5-5"
KEY = os.environ.get("ANTHROPIC_API_KEY", "")
UA = {"User-Agent": "Mozilla/5.0 (compatible; yuzawa-ski-board/1.0)"}


def http(url, data=None, headers=None, timeout=30):
    import time
    for n in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, cs = r.read(), r.headers.get_content_charset() or "utf-8"
            return raw.decode(cs, errors="replace")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            try:
                body = json.loads(body)["error"]["message"]
            except Exception:
                pass
            raise RuntimeError(f"HTTP {e.code} {url.split('/')[2]}: {body}"[:120])
        except Exception:
            if n == 2:
                raise
            time.sleep(3 * (n + 1))


class TextOnly(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg"}

    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, d):
        if not self.skip and d.strip():
            self.out.append(d.strip())


def page_text(url, limit=7000):
    p = TextOnly()
    p.feed(http(url))
    return re.sub(r"\n{2,}", "\n", "\n".join(p.out))[:limit]


# ---------- 天気 ----------
def weather(r, now):
    q = urllib.parse.urlencode({
        "latitude": r["lat"], "longitude": r["lon"], "elevation": r["elevation"],
        "current": "temperature_2m,weather_code,wind_speed_10m",
        "hourly": "snow_depth,snowfall",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,snowfall_sum,precipitation_probability_max",
        "timezone": "Asia/Tokyo", "past_days": 1, "forecast_days": 3,
    })
    j = json.loads(http("https://api.open-meteo.com/v1/forecast?" + q))
    hours = j["hourly"]["time"]
    i = hours.index(now.strftime("%Y-%m-%dT%H:00"))
    depth = j["hourly"]["snow_depth"][i]
    snow24 = sum(x or 0 for x in j["hourly"]["snowfall"][max(0, i - 23):i + 1])
    d = j["daily"]
    days = [{"date": d["time"][k], "code": d["weather_code"][k],
             "tmax": d["temperature_2m_max"][k], "tmin": d["temperature_2m_min"][k],
             "snow_cm": d["snowfall_sum"][k], "pop": d["precipitation_probability_max"][k]}
            for k in range(1, len(d["time"]))]
    c = j["current"]
    return {"temp": c["temperature_2m"], "code": c["weather_code"], "wind": c["wind_speed_10m"],
            "model_snow_depth_cm": None if depth is None else round(depth * 100),
            "snow24_cm": round(snow24, 1), "days": days}


# ---------- 公式サイト抽出 ----------
PROMPT = """以下は{name}スキー場の公式サイトから取得したテキストです。
書かれている内容だけから、次のキーを持つJSONを1つだけ返してください(説明文は不要)。
書かれていない項目は推測せず null にしてください。
- snow_depth_cm: 積雪量(cm, 数値)
- new_snow_cm: 新雪/前日比の降雪量(cm, 数値)
- courses_open: 滑走可能なコース数(数値)
- courses_total: 全コース数(数値)
- lifts_open: 運行中のリフト数(数値)
- lifts_total: 全リフト数(数値)
- lift_ticket_yen: 大人1日券の料金(円, 数値)
- status_note: 営業状況の短い要約(30字以内, 日本語)
- as_of: ページに書かれた情報の更新日時(書かれた表記のまま)

--- テキスト ---
{text}"""

NUM = ["snow_depth_cm", "new_snow_cm", "courses_open", "courses_total",
       "lifts_open", "lifts_total", "lift_ticket_yen"]


def site_info(r):
    text = "\n\n".join(page_text(u) for u in r["urls"])
    body = json.dumps({"model": MODEL, "max_tokens": 500, "messages": [
        {"role": "user", "content": PROMPT.format(name=r["name"], text=text)}]}).encode()
    res = http("https://api.anthropic.com/v1/messages", data=body, headers={
        "content-type": "application/json", "x-api-key": KEY, "anthropic-version": "2023-06-01"})
    raw = json.loads(res)["content"][0]["text"]
    d = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
    out = {k: (d.get(k) if isinstance(d.get(k), (int, float)) else None) for k in NUM}
    out["status_note"] = d.get("status_note") if isinstance(d.get("status_note"), str) else None
    out["as_of"] = d.get("as_of") if isinstance(d.get("as_of"), str) else None
    return out


# ---------- 混雑の推定 ----------
LEVELS = ["すいている", "ややすいている", "ふつう", "やや混雑", "混雑"]


def crowd(now, w):
    day, reasons = now.date(), []
    off = lambda x: x.weekday() >= 5 or jpholiday.is_holiday(x)
    if off(day):
        score = 70 if day.weekday() == 5 or jpholiday.is_holiday(day) else 60
        reasons.append("土日祝")
    elif off(day + timedelta(days=1)):
        score = 40; reasons.append("休日前")
    else:
        score = 20; reasons.append("平日")
    md = (day.month, day.day)
    if md >= (12, 28) or md <= (1, 4):
        score += 20; reasons.append("年末年始")
    elif (1, 10) <= md <= (1, 14) or (2, 8) <= md <= (2, 12) and off(day):
        score += 5
    if w["snow24_cm"] >= 10:
        score += 10; reasons.append("新雪")
    today = w["days"][0] if w["days"] else {}
    if (today.get("pop") or 0) >= 70 and (today.get("tmax") or -9) > 1:
        score -= 10; reasons.append("雨予報")
    score = max(0, min(100, score))
    return {"score": score, "level": min(4, score // 20), "label": LEVELS[min(4, score // 20)],
            "reasons": reasons}


def main():
    now = datetime.now(JST)
    old = {}
    if os.path.exists(OUT):
        old = {x["id"]: x for x in json.load(open(OUT, encoding="utf-8")).get("resorts", [])}
    resorts = json.load(open(os.path.join(ROOT, "config", "resorts.json"), encoding="utf-8"))
    result = []
    for r in resorts:
        prev = old.get(r["id"], {})
        item = {"id": r["id"], "name": r["name"], "site": r["site"]}
        try:
            item["weather"] = weather(r, now)
        except Exception as e:
            print(f"[{r['id']}] weather NG: {e}", file=sys.stderr)
            item["weather"] = prev.get("weather")
            item["weather_error"] = str(e)[:120]
        try:
            if not KEY:
                raise RuntimeError("ANTHROPIC_API_KEY 未設定")
            item["info"] = site_info(r)
            item["info_fetched_at"] = now.isoformat(timespec="minutes")
        except Exception as e:
            print(f"[{r['id']}] site NG: {e}", file=sys.stderr)
            item["info"] = prev.get("info")
            item["info_fetched_at"] = prev.get("info_fetched_at")
            item["info_error"] = str(e)[:120]
        w = item["weather"]
        item["crowd"] = crowd(now, w) if w else None
        result.append(item)
    json.dump({"updated_at": now.isoformat(timespec="minutes"), "resorts": result},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
