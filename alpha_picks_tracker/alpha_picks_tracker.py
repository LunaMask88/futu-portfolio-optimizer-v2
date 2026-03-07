"""
Seeking Alpha - 投资组合持仓追踪器
每日自动抓取持仓数据，保存到 Excel 文件

运行方式：
  python3 alpha_picks_tracker.py          # 手动运行（显示浏览器）
  定时任务通过 launchd 自动调用（浏览器移至屏幕外）
"""

import sys
import time
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup
import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from playwright.sync_api import sync_playwright

# ── 配置 ──────────────────────────────────────────────────────────────
EXCEL_FILE   = Path(__file__).parent / "alpha_picks_holdings.xlsx"
PROFILE_DIR  = Path(__file__).parent / "chrome_profile"
PORTFOLIO_URL = "https://seekingalpha.com/alpha-picks/picks/current"

COLUMNS = ["日期", "股票代码", "公司名称", "推荐日期", "总回报%", "行业", "Quant评级", "持仓占比%"]


# ── 登录检测 ──────────────────────────────────────────────────────────

def _safe_content(page) -> str:
    """获取页面 HTML，若页面仍在导航则等待后重试一次。"""
    try:
        return page.content()
    except Exception:
        time.sleep(5)
        return page.content()


def ensure_logged_in(page, interactive: bool) -> bool:
    try:
        page.goto(PORTFOLIO_URL, wait_until="domcontentloaded", timeout=60000)
    except Exception:
        pass
    time.sleep(10)

    needs_login = (
        "login"     in page.url
        or "sign-in"    in page.url
        or "subscribe"  in page.url   # Cookie 过期后会重定向到此
        or "Sign In"    in _safe_content(page)
    )

    if needs_login:
        if interactive:
            print("检测到未登录，请在浏览器中手动登录 Seeking Alpha...")
            print("登录完成后回到此处按 Enter 继续...")
            input()
            try:
                page.goto(PORTFOLIO_URL, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass
            time.sleep(10)
        else:
            print("[ERROR] Cookie 已过期或被重定向，需要重新登录。")
            print(f"  当前页面: {page.url}")
            print("请手动运行：python3 ~/Desktop/Futu\\ Portfolio\\ Optimizer\\ V2/alpha_picks_tracker/alpha_picks_tracker.py")
            return False

    print(f"已登录，当前页面: {page.url}")
    return True


# ── 数据抓取 ──────────────────────────────────────────────────────────

def fetch_holdings(page) -> list[dict]:
    print(f"正在访问: {PORTFOLIO_URL}")

    # 等待表格渲染
    try:
        page.wait_for_selector('[data-test-id="table-body"]', timeout=30000)
    except Exception:
        print("等待超时，尝试继续解析...")

    # 滚动触发懒加载
    for _ in range(8):
        page.keyboard.press("End")
        time.sleep(1)
    page.keyboard.press("Home")
    time.sleep(2)

    html = page.content()
    return parse_holdings(html)


def _pct_to_float(text: str):
    """'-2.86%' → -0.0286，解析失败则原样返回"""
    try:
        return float(text.strip().rstrip("%")) / 100
    except (ValueError, AttributeError):
        return text


def parse_holdings(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    today = datetime.now().strftime("%Y-%m-%d")

    tbody = soup.find(attrs={"data-test-id": "table-body"})
    if not tbody:
        print("未找到表格数据，请检查页面结构")
        return []

    rows = tbody.find_all("tr")
    print(f"找到 {len(rows)} 条持仓记录")

    holdings = []
    for row in rows:
        cols = row.find_all(["th", "td"])
        if len(cols) < 6:
            continue

        # 公司名称（第1列 th）
        name_div = cols[0].find(class_="text-large-b")
        company = name_div.get_text(strip=True) if name_div else "N/A"

        # 股票代码（第2列 td → a 标签）
        ticker_a = cols[1].find("a")
        ticker = ticker_a.get_text(strip=True).upper() if ticker_a else "N/A"

        # 推荐日期（第3列）
        rec_date = cols[2].get_text(strip=True) or "N/A"

        # 总回报%（第4列）
        ret_div = cols[3].find("div")
        total_return = ret_div.get_text(strip=True) if ret_div else cols[3].get_text(strip=True) or "N/A"

        # 行业（第5列）
        sector = cols[4].get_text(strip=True) or "N/A"

        # Quant评级（第6列）
        badge = cols[5].find(attrs={"data-test-id": "quant-badge"})
        quant = badge.get_text(strip=True) if badge else "N/A"

        # 持仓占比（第7列）
        holding = cols[6].get_text(strip=True) if len(cols) > 6 else "N/A"

        holdings.append({
            "日期":      today,
            "股票代码":  ticker,
            "公司名称":  company,
            "推荐日期":  rec_date,
            "总回报%":   _pct_to_float(total_return),
            "行业":      sector,
            "Quant评级": quant,
            "持仓占比%": _pct_to_float(holding),
        })

    return holdings


# ── Excel 写入 ────────────────────────────────────────────────────────

def save_to_excel(holdings: list[dict]):
    if not holdings:
        print("没有数据可保存。")
        return

    today = holdings[0]["日期"]
    new_df = pd.DataFrame(holdings, columns=COLUMNS)

    if EXCEL_FILE.exists():
        wb = load_workbook(EXCEL_FILE)
        # 若当天 sheet 已存在则删除重建
        if today in wb.sheetnames:
            del wb[today]
        wb.save(EXCEL_FILE)

    with pd.ExcelWriter(EXCEL_FILE, engine="openpyxl",
                        mode="a" if EXCEL_FILE.exists() else "w") as writer:
        new_df.to_excel(writer, sheet_name=today, index=False)

    _style_excel(EXCEL_FILE, sheet_name=today)

    print(f"\n已保存至: {EXCEL_FILE}（Sheet: {today}）")
    print(f"本次写入 {len(new_df)} 条")


def _style_excel(path: Path, sheet_name: str = None):
    wb = load_workbook(path)
    ws = wb[sheet_name] if sheet_name else wb.active

    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    thin = Side(style="thin", color="CCCCCC")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border

    for row_idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
        fill = PatternFill(
            start_color="EBF3FB" if row_idx % 2 == 0 else "FFFFFF",
            end_color="EBF3FB" if row_idx % 2 == 0 else "FFFFFF",
            fill_type="solid"
        )
        for cell in row:
            cell.fill = fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = border

    # 百分比列格式
    pct_cols = {i + 1 for i, col in enumerate(COLUMNS) if col in ("总回报%", "持仓占比%")}
    for col_idx, col in enumerate(ws.columns, start=1):
        for cell in col:
            if cell.row > 1 and col_idx in pct_cols:
                cell.number_format = "0.00%"
        max_len = max((len(str(c.value or "")) for c in col), default=8)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 35)

    ws.row_dimensions[1].height = 22
    ws.freeze_panes = "A2"
    wb.save(path)


# ── 入口 ──────────────────────────────────────────────────────────────

def main():
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)

    interactive = sys.stdin.isatty()
    print(f"运行模式: {'交互式' if interactive else '定时任务'}")

    args = ["--disable-blink-features=AutomationControlled"]
    if not interactive:
        args.append("--window-position=3000,0")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR),
            channel="chrome",
            headless=False,
            viewport={"width": 1440, "height": 900},
            args=args,
        )
        page = context.new_page()

        try:
            if not ensure_logged_in(page, interactive):
                return
            holdings = fetch_holdings(page)
            save_to_excel(holdings)
        finally:
            context.close()


if __name__ == "__main__":
    main()
