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

PROXY_MODE_DESC = {
    "none": "不使用代理",
    "system": "跟随系统代理",
    "custom": "使用指定代理",
}
# 兼容常见写法，大小写不敏感
PROXY_MODE_ALIAS = {
    "off": "none", "no": "none", "false": "none", "direct": "none", "disable": "none",
    "auto": "system", "env": "system", "default": "system", "win": "system",
    "manual": "custom", "specified": "custom", "url": "custom",
}
PROXY_HINT = "；若当前网络需要代理，请在 config.yaml 的 options.proxy 中把 mode 设为 system 或 custom"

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


def mask_proxy(url):
    """隐藏代理地址里的账号密码，避免写进日志"""
    if not url:
        return ""
    return re.sub(r"//([^:@/]+):([^@/]*)@", r"//\1:***@", url)


def normalize_proxy(raw):
    """把 options.proxy 规范化为 {"mode": ..., "url": ...}，非法配置回退 none"""
    if raw is None:
        return {"mode": "none", "url": ""}
    if isinstance(raw, str):
        raw = {"mode": raw}
    if not isinstance(raw, dict):
        log("options.proxy 配置格式不正确（应为字典或字符串），已按不使用代理处理", level="WARN")
        return {"mode": "none", "url": ""}

    mode = str(raw.get("mode", "none")).strip().lower()
    mode = PROXY_MODE_ALIAS.get(mode, mode)
    url = str(raw.get("url") or "").strip()

    if mode not in PROXY_MODE_DESC:
        log(f"未知的代理模式 {mode!r}，已回退为 none（可选: none / system / custom）", level="WARN")
        mode = "none"

    if mode == "custom":
        if not url:
            log("proxy.mode 为 custom 但未填写 proxy.url，已回退为 none", level="WARN")
            mode = "none"
        elif not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", url):
            url = "http://" + url
            log(f"proxy.url 缺少协议头，已自动补全为 {mask_proxy(url)}", level="WARN")
        elif not re.match(r"^https?://", url, re.IGNORECASE):
            log(f"proxy.url 仅支持 http/https 代理，当前为 {mask_proxy(url)}，"
                "如需 socks5 请自行安装 PySocks 并改用 http 代理", level="WARN")
    else:
        url = ""

    return {"mode": mode, "url": url}


def create_session(proxy):
    """按代理配置创建 cloudscraper 会话"""
    scraper = cloudscraper.create_scraper()
    mode = proxy.get("mode", "none")
    if mode == "custom":
        url = proxy.get("url", "")
        scraper.trust_env = False  # 关闭环境变量代理，避免覆盖显式配置
        scraper.proxies = {"http": url, "https": url}
    elif mode == "system":
        scraper.trust_env = True   # 交给 requests 读取系统代理与环境变量
    else:
        scraper.trust_env = False
        scraper.proxies = {}
    return scraper


def describe_proxy(proxy):
    mode = proxy.get("mode", "none")
    desc = PROXY_MODE_DESC.get(mode, mode)
    if mode == "custom":
        desc += f"（{mask_proxy(proxy.get('url', ''))}）"
    return desc


def save_server_response(content, url=None):
    """把服务器原始返回追加写入 responses.txt，返回本次请求编号"""
    global _req_counter
    _req_counter += 1
    req_id = _req_counter
    timestamp = datetime.now().strftime("[%Y-%m-%d %H:%M:%S]")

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
                "  # 是否启用多账号轮换，true 时按 cookies 顺序逐个签到\n"
                "  rotate_accounts: true\n"
                "  # 单次 HTTP 请求的超时时间(秒)\n"
                "  timeout: 15\n"
                "  # 签到前的随机延迟范围(秒)，每次从区间内随机取值等待\n"
                "  delay_range: [1, 5]\n"
                "  # 单个账号签到失败后的重试次数(不含首次)\n"
                "  retry_times: 3\n"
                "  # 每次重试之间的等待间隔(秒)\n"
                "  retry_interval: 10\n"
                "  proxy:\n"
                "    # 代理模式: none=不使用代理 | system=跟随系统代理 | custom=使用指定代理\n"
                "    mode: \"none\"\n"
                "    # 代理地址，仅 mode 为 custom 时生效，支持 http/https，例如 http://127.0.0.1:7890\n"
                "    url: \"http://127.0.0.1:7890\"\n"
            )
        log("未找到 config.yaml，已创建模板，请填写后重试。", level="FATAL")
        raise FileNotFoundError("未找到 config.yaml，已创建模板，请填写后重试。")

    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    base_url = config.get("site", {}).get("url", "").rstrip("/")
    cookie_list = config.get("auth", {}).get("cookies", [])
    options = config.get("options", {})
    timeout = options.get("timeout", 15)
    delay_range = options.get("delay_range", [0, 0])
    retry_times = options.get("retry_times", 1)
    retry_interval = options.get("retry_interval", 5)
    proxy = normalize_proxy(options.get("proxy"))

    return base_url, cookie_list, options, timeout, delay_range, retry_times, retry_interval, proxy


def parse_cookie(cookie_str):
    cookies = {}
    for item in cookie_str.split(";"):
        if "=" in item:
            parts = item.strip().split("=", 1)
            if len(parts) == 2:
                cookies[parts[0].strip()] = parts[1].strip()
    return cookies


def fetch_formhash(session, base_url, cookies, headers, timeout):
    try:
        resp = session.get(base_url, headers=headers, cookies=cookies, timeout=timeout)
        html = resp.text
        patterns = [r"formhash=([a-zA-Z0-9]+)", r'name="formhash"\s+value="([a-zA-Z0-9]+)"']
        for pattern in patterns:
            m = re.search(pattern, html)
            if m:
                return m.group(1)

        # 失败时把原始页面存档，方便对照排查
        req_id = save_server_response(html, resp.url)
        log(f"获取 formhash 失败，服务器返回内容已保存至 {RESPONSE_FILE} (ReqID: {req_id})", level="ERROR")

    except Exception as e:
        log(f"获取 formhash 过程中出现网络错误: {e}{PROXY_HINT}", level="WARN")
    return None


def fetch_continuous_days(session, base_url, cookies, headers, timeout):
    try:
        sign_page = f"{base_url}/k_misign-sign.html"
        resp = session.get(sign_page, headers=headers, cookies=cookies, timeout=timeout)
        m = re.search(r'<input type="hidden" class="hidnum" id="lxdays" value="(\d+)">', resp.text)

        if not m:
            req_id = save_server_response(resp.text, resp.url)
            log(f"获取连续签到天数失败，服务器返回内容已保存至 {RESPONSE_FILE} (ReqID: {req_id})", level="WARN")

        return m.group(1) if m else None
    except Exception as e:
        log(f"获取连续签到天数网络错误: {e}{PROXY_HINT}", level="WARN")
        return None


def sign_account(base_url, cookie_str, timeout, proxy):
    cookies = parse_cookie(cookie_str)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
        "Referer": base_url + "/",
        "Origin": base_url,
    }
    session = create_session(proxy)

    formhash = fetch_formhash(session, base_url, cookies, headers, timeout)
    if not formhash:
        return "失败：获取 formhash 异常（网络或登录失效）"

    url = f"{base_url}/k_misign-sign.html?operation=qiandao&format=button&formhash={formhash}"
    try:
        resp = session.get(url, headers=headers, cookies=cookies, timeout=timeout)
        text = resp.text.strip()

        req_id = save_server_response(text, resp.url)

        # 被重定向说明 Cookie 失效或遭防 CC 拦截
        if resp.url != url:
            log(f"签到请求被重定向！原URL: {url} -> 实际到达: {resp.url} (ReqID: {req_id})。通常意味着Cookie已失效或被防CC机制拦截",
                level="ERROR")
            return f"失败：请求被重定向至其他页面 (详情请查看 {RESPONSE_FILE}, ID: {req_id})"

        log(f"签到接口已响应，返回内容已保存至 {RESPONSE_FILE} (ReqID: {req_id})", level="TRACE")

        # 返回可能是 HTML 也可能是 XML，统一以文本特征判断结果
        if "获得随机奖励" in text:
            m = re.search(r"获得随机奖励\s*(.*?)。", text)
            reward = m.group(1) if m else "未知"
            msg = f"签到成功，奖励：{reward}"
        elif "今日已签" in text or "已签到" in text:
            msg = "今日已签，明日再来~"
        else:
            log(f"签到请求返回异常 (ReqID: {req_id})，请对照 {RESPONSE_FILE} 排查", level="ERROR")
            return f"失败：服务器返回异常内容 (详情请查看 {RESPONSE_FILE}, ID: {req_id})"

        days = fetch_continuous_days(session, base_url, cookies, headers, timeout)
        if days:
            msg += f" | 连续: {days}天"
        return msg
    except Exception as e:
        log(f"签到请求发生网络异常: {e}{PROXY_HINT}", level="WARN")
        return f"失败：请求过程中发生网络异常 {type(e).__name__}"


def main():
    try:
        current_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
        config_path = os.path.join(current_dir, "config.yaml")
        base_url, cookie_list, options, timeout, delay_range, retry_times, retry_interval, proxy = load_config(config_path)
    except Exception as e:
        send_notification("❌ 配置错误", str(e))
        sys.exit()

    log(f"代理模式: {describe_proxy(proxy)}", level="INFO")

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
            res = sign_account(base_url, cookie_str, timeout, proxy)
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