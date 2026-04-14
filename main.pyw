import os
import re
import sys
import time
import random
import cloudscraper
import pyperclip
import yaml
from datetime import datetime
from winotify import Notification, audio

LOG_FILE = "logs.txt"
RESPONSE_FILE = "responses.txt"
LOG_LEVELS = ["TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL"]

_req_counter = 0


def log(msg, level="INFO"):
    if level not in LOG_LEVELS:
        level = "INFO"
    timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")
    line = f"{timestamp} [{level}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# 【修改点】：增加 url 参数
def save_server_response(content, url=None):
    global _req_counter
    _req_counter += 1
    req_id = _req_counter
    timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")

    # 如果有 url 就拼接到头部
    url_str = f"[URL: {url}] " if url else ""
    separator = f"\n{'=' * 60}\n[ReqID: {req_id}] {url_str}{timestamp}\n{'=' * 60}\n"
    save_text = f"{separator}{content}\n"

    try:
        with open(RESPONSE_FILE, "a", encoding="utf-8") as f:
            f.write(save_text)
    except Exception as e:
        log(f"写入 {RESPONSE_FILE} 失败: {e}", level="ERROR")

    return req_id


def send_notification(title, msg, copy_to_clipboard=False):
    if copy_to_clipboard:
        try:
            pyperclip.copy(msg)
        except Exception:
            msg += "\n\n⚠️ 无法复制到剪贴板"
    try:
        toast = Notification(
            app_id="Discuz AutoSign",
            title=title,
            msg=msg,
            duration="short"
        )
        toast.set_audio(audio.Default, loop=False)
        toast.show()
    except Exception as e:
        log(f"通知失败: {e}", level="ERROR")
    log(f"{title}: {msg}", level="INFO")


def load_config(config_path):
    if not os.path.exists(config_path):
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(
                "site:\n"
                "  url: \"https://example.com\"\n\n"
                "auth:\n"
                "  cookies:\n"
                "    - \"xxx=yyy;mmm=nnn\"\n\n"
                "options:\n"
                "  rotate_accounts: true\n"
                "  timeout: 15\n"
                "  delay_range: [1, 5]\n"
                "  retry_times: 3\n"
                "  retry_interval: 10\n"
            )
        log("未找到 config.yaml，已创建模板，请填写后重试。", level="FATAL")
        raise FileNotFoundError("未找到 config.yaml，已创建模板，请填写后重试。")

    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    base_url = config.get("site", {}).get("url", "").rstrip("/")
    cookie_list = config.get("auth", {}).get("cookies", [])
    options = config.get("options", {})
    timeout = options.get("timeout", 15)
    delay_range = options.get("delay_range", [0, 0])
    retry_times = options.get("retry_times", 1)
    retry_interval = options.get("retry_interval", 5)

    return base_url, cookie_list, options, timeout, delay_range, retry_times, retry_interval


def parse_cookie(cookie_str):
    cookies = {}
    for item in cookie_str.split(";"):
        if "=" in item:
            parts = item.strip().split("=", 1)
            if len(parts) == 2:
                cookies[parts[0].strip()] = parts[1].strip()
    return cookies


def fetch_formhash(base_url, cookies, headers, timeout):
    try:
        scraper = cloudscraper.create_scraper()
        resp = scraper.get(base_url, headers=headers, cookies=cookies, timeout=timeout)
        html = resp.text
        patterns = [r"formhash=([a-zA-Z0-9]+)", r'name="formhash"\s+value="([a-zA-Z0-9]+)"']
        for pattern in patterns:
            m = re.search(pattern, html)
            if m:
                return m.group(1)

        # 【修改点】：传入 resp.url
        req_id = save_server_response(html, resp.url)
        log(f"获取 formhash 失败，服务器返回内容已保存至 {RESPONSE_FILE} (ReqID: {req_id})", level="ERROR")

    except Exception as e:
        log(f"获取 formhash 过程中出现网络错误: {e}", level="WARN")
    return None


def fetch_continuous_days(base_url, cookies, headers, timeout):
    try:
        scraper = cloudscraper.create_scraper()
        sign_page = f"{base_url}/k_misign-sign.html"
        resp = scraper.get(sign_page, headers=headers, cookies=cookies, timeout=timeout)
        m = re.search(r'<input type="hidden" class="hidnum" id="lxdays" value="(\d+)">', resp.text)

        if not m:
            # 【修改点】：传入 resp.url
            req_id = save_server_response(resp.text, resp.url)
            log(f"获取连续签到天数失败，服务器返回内容已保存至 {RESPONSE_FILE} (ReqID: {req_id})", level="WARN")

        return m.group(1) if m else None
    except Exception as e:
        log(f"获取连续签到天数网络错误: {e}", level="WARN")
        return None


def sign_account(base_url, cookie_str, timeout):
    cookies = parse_cookie(cookie_str)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
        "Referer": base_url + "/",
        "Origin": base_url,
    }

    formhash = fetch_formhash(base_url, cookies, headers, timeout)
    if not formhash:
        return "失败：获取 formhash 异常（网络或登录失效）"

    url = f"{base_url}/k_misign-sign.html?operation=qiandao&format=button&formhash={formhash}"
    try:
        scraper = cloudscraper.create_scraper()
        resp = scraper.get(url, headers=headers, cookies=cookies, timeout=timeout)
        text = resp.text.strip()

        req_id = save_server_response(text, resp.url)

        # 检测重定向
        if resp.url != url:
            log(f"签到请求被重定向！原URL: {url} -> 实际到达: {resp.url} (ReqID: {req_id})。通常意味着Cookie已失效或被防CC机制拦截",
                level="ERROR")
            return f"失败：请求被重定向至其他页面 (详情请查看 {RESPONSE_FILE}, ID: {req_id})"

        log(f"签到接口已响应，返回内容已保存至 {RESPONSE_FILE} (ReqID: {req_id})", level="TRACE")

        # 【终极优化判断逻辑】：以“是否拿到奖励”作为最高优先级，完全无视返回的是HTML还是XML
        if "获得随机奖励" in text:
            m = re.search(r"获得随机奖励\s*(.*?)。", text)
            reward = m.group(1) if m else "未知"
            msg = f"签到成功，奖励：{reward}"
        elif "今日已签" in text or "已签到" in text:
            # 走到这里说明只有签到状态，没有奖励（对应那个简短的XML）
            msg = "今日已签，明日再来~"
        else:
            # 真正的异常
            log(f"签到请求返回异常 (ReqID: {req_id})，请对照 {RESPONSE_FILE} 排查", level="ERROR")
            return f"失败：服务器返回异常内容 (详情请查看 {RESPONSE_FILE}, ID: {req_id})"

        days = fetch_continuous_days(base_url, cookies, headers, timeout)
        if days:
            msg += f" | 连续: {days}天"
        return msg
    except Exception as e:
        return f"失败：请求过程中发生网络异常 {type(e).__name__}"

def main():
    try:
        current_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
        config_path = os.path.join(current_dir, "config.yaml")
        base_url, cookie_list, options, timeout, delay_range, retry_times, retry_interval = load_config(config_path)
    except Exception as e:
        send_notification("❌ 配置错误", str(e))
        sys.exit()

    results = []
    has_error = False

    for idx, cookie_str in enumerate(cookie_list):
        if delay_range[1] > 0:
            wait_time = random.randint(delay_range[0], delay_range[1])
            log(f"账号 {idx + 1} 随机延迟 {wait_time} 秒...", level="INFO")
            time.sleep(wait_time)

        success = False
        res = ""
        for i in range(retry_times):
            res = sign_account(base_url, cookie_str, timeout)
            if "失败" not in res:
                success = True
                break
            else:
                log(f"账号 {idx + 1} 第 {i + 1} 次尝试失败: {res}，{retry_interval}秒后重试...", level="WARN")
                if i < retry_times - 1:
                    time.sleep(retry_interval)

        results.append(res)
        if not success:
            has_error = True

        if options.get("rotate_accounts", True) and idx < len(cookie_list) - 1:
            time.sleep(2)

    final_msg = "\n".join(f"{idx + 1}. {res}" for idx, res in enumerate(results))
    title = "✅ 签到完成" if not has_error else "⚠️ 签到异常"
    send_notification(title, final_msg)

if __name__ == "__main__":
    main()