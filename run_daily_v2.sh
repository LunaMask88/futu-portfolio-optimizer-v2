#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────
# Futu Portfolio Optimizer V2 · 每日定时启动脚本
# 用法：手动运行  →  bash run_daily_v2.sh
#       自动运行  →  由 launchd 每日 09:00 调用
# ─────────────────────────────────────────────────────────────────

# launchd 启动时 getcwd 可能失败，先切到安全目录
cd /tmp

# launchd 的 PATH 不含 node/npx，手动补上
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:$PATH"

# 防止 Mac 在 pipeline 运行期间重新进入休眠（待机唤醒场景下 CPU 也保持全速）
caffeinate -i -s &
_CAFFEINATE_PID=$!

# 加载本地环境变量（API Key 等，不提交到 git）
SCRIPT_DIR="${SCRIPT_DIR:-/Users/10026259/Desktop/Futu Portfolio Optimizer V2}"
if [[ -n "$CI" ]]; then
  PYTHON="${PYTHON:-python3}"
else
  PYTHON="/Library/Frameworks/Python.framework/Versions/3.14/bin/python3"
fi
if [[ -f "$SCRIPT_DIR/.env.local" ]]; then
  set -a
  source "$SCRIPT_DIR/.env.local"
  set +a
fi
PY_SCRIPT="$SCRIPT_DIR/daily_record.py"
LOG_DIR="$SCRIPT_DIR/run_history_v2"
LOG_FILE="$LOG_DIR/run.log"

# 确保日志目录存在
mkdir -p "$LOG_DIR"

# ── 补跑检查：如果今日数据已生成且邮件已发，跳过（防止 12:00 重复执行）──
_TODAY=$(date +%Y%m%d)
_DONE_FLAG="$LOG_DIR/.done_${_TODAY}"
if [[ -f "$_DONE_FLAG" ]]; then
  echo "$(date '+%Y-%m-%d %H:%M:%S')  [跳过] 今日任务已完成（${_DONE_FLAG} 存在），不重复执行" >> "$LOG_FILE"
  exit 0
fi

# 周末处理（date +%u: 1=周一 … 7=周日）
_DOW=$(date +%u)
if [[ $_DOW -eq 6 ]]; then
    # 周六：运行周度复盘推送
    echo "" >> "$LOG_FILE"
    echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
    echo "  周度复盘推送  运行时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
    gtimeout 300 "$PYTHON" "$SCRIPT_DIR/weekly_summary.py" >> "$LOG_FILE" 2>&1
    echo "  周度复盘完成: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    # ── 十倍股雷达（每周六，最多 15 分钟）────────────────────────────
    echo "" >> "$LOG_FILE"
    echo "  [weekly] 十倍股雷达筛选开始: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    sleep 30
    gtimeout 900 "$PYTHON" "$SCRIPT_DIR/tenx_screener.py" >> "$LOG_FILE" 2>&1
    echo "  [weekly] 十倍股雷达完成: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    # ── 聪明钱投资池策略（每周六，最多 5 分钟）────────────────────────
    echo "" >> "$LOG_FILE"
    echo "  [weekly] 投资池策略计算开始: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    gtimeout 300 "$PYTHON" "$SCRIPT_DIR/invest_pool_strategy.py" >> "$LOG_FILE" 2>&1
    echo "  [weekly] 投资池策略完成: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
    touch "$_DONE_FLAG"
    exit 0
elif [[ $_DOW -eq 7 ]]; then
    # 周日：跳过（中期选举简报通过 Admin 后台手动发送）
    echo "$(date '+%Y-%m-%d %H:%M:%S')  [跳过] 今日为周日，不执行" >> "$LOG_FILE"
    touch "$_DONE_FLAG"
    exit 0
fi

# ── 等待网络就绪（最多 3 分钟）─────────────────────────────────────────────
{
  echo ""
  echo "  [网络检测] 开始等待: $(date '+%Y-%m-%d %H:%M:%S')"
} >> "$LOG_FILE"
_NET_WAIT=0
_NET_OK=0
until [ $_NET_OK -ge 3 ] || [ $_NET_WAIT -ge 180 ]; do
  if curl -s --max-time 5 "https://query2.finance.yahoo.com" -o /dev/null 2>/dev/null; then
    _NET_OK=$((_NET_OK + 1))
  else
    _NET_OK=0
    sleep 5
    _NET_WAIT=$((_NET_WAIT + 5))
  fi
done
if [ $_NET_WAIT -ge 180 ]; then
  echo "  [网络检测] ⚠ 等待网络超时（180s），继续执行（部分下载可能失败）" >> "$LOG_FILE"
else
  echo "  [网络检测] ✓ 网络就绪（等待 ${_NET_WAIT}s，连续3次 HTTPS 成功）" >> "$LOG_FILE"
fi

# 提升文件描述符上限（macOS 默认 256，yfinance 批量下载可能耗尽）
ulimit -n 4096

# 写入分隔线 + 时间戳
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  V2 每日优化  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 运行主力优化器，stdout/stderr 均追加到日志（超时 30 分钟）
gtimeout 1800 "$PYTHON" "$PY_SCRIPT" >> "$LOG_FILE" 2>&1
EXIT_CODE=$?
[ "$EXIT_CODE" -eq 124 ] && echo "  ⚠ 主优化器超时（>1800s），已终止" >> "$LOG_FILE"

# 记录退出状态
{
  echo ""
  echo "  退出码: $EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 主任务失败时自动重试一次（等待 3 分钟让网络/进程充分初始化）
if [ "$EXIT_CODE" -ne 0 ]; then
  {
    echo ""
    echo "  [重试] 主任务失败（退出码=$EXIT_CODE），等待 180s 后自动重试..."
  } >> "$LOG_FILE"
  sleep 180
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  V2 每日优化（重试）运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
  gtimeout 1800 "$PYTHON" "$PY_SCRIPT" >> "$LOG_FILE" 2>&1
  EXIT_CODE=$?
  [ "$EXIT_CODE" -eq 124 ] && echo "  ⚠ 主优化器重试超时（>1800s），已终止" >> "$LOG_FILE"
  {
    echo ""
    echo "  [重试] 退出码: $EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
fi

# 运行高股息低波动子模型（与主模型同步更新）
HK_SCRIPT="$SCRIPT_DIR/high_dividend_low_vol/daily_review.py"
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  高股息低波动模型  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

gtimeout 300 "$PYTHON" "$HK_SCRIPT" >> "$LOG_FILE" 2>&1
HK_EXIT_CODE=$?
[ "$HK_EXIT_CODE" -eq 124 ] && echo "  ⚠ 高股息模型超时（>300s），已终止" >> "$LOG_FILE"

{
  echo ""
  echo "  退出码: $HK_EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 更新 IB Paper Trading 组合 + 生成仪表盘 + 上传 KV
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  IB Paper Trading 每日更新  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

gtimeout 300 "$PYTHON" "$SCRIPT_DIR/ib_paper_portfolios.py" >> "$LOG_FILE" 2>&1
IB_EXIT=$?
[ "$IB_EXIT" -eq 124 ] && echo "  ⚠ IB Paper 超时（>300s），已终止" >> "$LOG_FILE"

# ib_paper_portfolios.py 失败时记录告警（但不中断，ib_dashboard.py 仍用旧数据生成）
if [ "$IB_EXIT" -ne 0 ]; then
  echo "  [告警] ib_paper_portfolios.py 失败（退出码=$IB_EXIT），dashboard 将使用昨日数据" >> "$LOG_FILE"
fi

gtimeout 120 "$PYTHON" "$SCRIPT_DIR/ib_dashboard.py" >> "$LOG_FILE" 2>&1
IB_DASH_EXIT=$?
[ "$IB_DASH_EXIT" -eq 124 ] && echo "  ⚠ IB Dashboard 超时（>120s），已终止" >> "$LOG_FILE"

{
  echo ""
  echo "  退出码: $IB_EXIT (portfolios) / $IB_DASH_EXIT (dashboard)  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# 更新主页净值图（chart_data.js）
NAV_SCRIPT="$SCRIPT_DIR/website/generate_nav.py"
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  净值图表更新  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

gtimeout 600 "$PYTHON" "$NAV_SCRIPT" >> "$LOG_FILE" 2>&1
NAV_EXIT_CODE=$?

{
  echo ""
  [ "$NAV_EXIT_CODE" -eq 124 ] && echo "  ⚠ 净值图表更新超时（>600s），已跳过，流水线继续"
  echo "  退出码: $NAV_EXIT_CODE  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
} >> "$LOG_FILE"

# ── 刷新 Tracker 数据（内部人 Form 4 + 国会交易）────────────────────────────
# SEC EDGAR 无 IP 限制，通过 Worker 调用；国会数据需本机 Python 抓（Worker IP 被封）
NPX="/usr/local/bin/npx"
KV_ID="a19249b2148042b38f7830b98b6f58aa"
export npm_config_cache=/tmp/npm-cache
if [ -n "$ADMIN_SECRET" ]; then
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  Tracker 数据刷新  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"

  # 内部人交易（本机 Python 扫描 EDGAR，绕过 Worker 50 子请求限制）
  INSIDER_RESULT=$(gtimeout 900 "$PYTHON" - <<'PYEOF' 2>/dev/null
import json, re, urllib.request, datetime, time, sys, os, subprocess

KV_ID   = 'a19249b2148042b38f7830b98b6f58aa'
SEC_UA  = 'QuantEdge research contact@quantedgefund.com'
MIN_VAL = 50_000
LIMIT   = 100   # EDGAR 每日最多返回条数
WINDOW  = 5     # 扫描最近 N 个交易日

def business_days_back(n):
    dates, d = [], datetime.date.today()
    while len(dates) < n:
        if d.weekday() < 5:
            dates.append(d.isoformat())
        d -= datetime.timedelta(days=1)
    return dates

def edgar_fetch(url, retries=2):
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': SEC_UA, 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except Exception as e:
            if attempt < retries:
                time.sleep(1.5)
            else:
                raise

def get_xml(url, retries=1):
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': SEC_UA})
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.read().decode('utf-8', errors='replace')
        except Exception as e:
            if attempt < retries:
                time.sleep(1)
            else:
                return None

def parse_form4(xml, accession, file_date):
    def get(tag, scope=None):
        s = scope or xml
        m = re.search(rf'<{tag}[^>]*>([\s\S]*?)</{tag}>', s, re.I)
        if not m: return ''
        inner = m.group(1)
        v = re.search(r'<value>\s*([^<]*)\s*</value>', inner, re.I)
        return (v.group(1) if v else re.sub(r'<[^>]*>', '', inner)).strip()

    ticker   = get('issuerTradingSymbol').upper()
    company  = get('issuerName')
    owner    = get('rptOwnerName')
    is_off   = bool(re.search(r'<isOfficer>\s*(1|true)\s*</isOfficer>', xml, re.I))
    is_dir   = bool(re.search(r'<isDirector>\s*(1|true)\s*</isDirector>', xml, re.I))
    title    = get('officerTitle') or ('Director' if is_dir else 'Insider')

    if not ticker or len(ticker) > 6 or not company:
        return []

    trades = []
    for block in re.finditer(r'<nonDerivativeTransaction>([\s\S]*?)</nonDerivativeTransaction>', xml):
        tx = block.group(1)
        tg = lambda tag: get(tag, tx)
        if tg('transactionCode') != 'P': continue
        if tg('transactionAcquiredDisposedCode') == 'D': continue
        shares = float(tg('transactionShares').replace(',', '') or 0)
        price  = float(tg('transactionPricePerShare').replace(',', '') or 0)
        if not shares or not price: continue
        value  = round(shares * price)
        if value < MIN_VAL: continue
        tx_date = tg('transactionDate') or file_date

        def score(v, t, off, dir_):
            s = (4 if v>=1_000_000 else 3 if v>=500_000 else 2 if v>=100_000 else 1)
            tl = t.lower()
            s += (3 if 'chief executive' in tl or ' ceo' in tl or tl=='ceo'
                  else 2 if 'chief financial' in tl or ' cfo' in tl or 'president' in tl
                  else 1 if off else 0.5 if dir_ else 0)
            return s

        sig = score(value, title, is_off, is_dir)
        trades.append({
            'ticker': ticker, 'company': company, 'owner': owner,
            'title': title, 'isOfficer': is_off, 'isDirector': is_dir,
            'shares': round(shares), 'price': round(price, 2), 'value': value,
            'txDate': tx_date, 'fileDate': file_date,
            'signal': ('极强' if sig>=6 else '强' if sig>=4 else '中' if sig>=2 else '弱'),
            'signalScore': sig, 'accession': accession,
        })
    return trades

all_trades = []
seen_acc   = set()

for date in business_days_back(WINDOW):
    try:
        url  = f'https://efts.sec.gov/LATEST/search-index?forms=4&dateRange=custom&startdt={date}&enddt={date}&_size={LIMIT}'
        data = edgar_fetch(url)
        hits = data.get('hits', {}).get('hits', [])[:LIMIT]
        if not hits:
            time.sleep(0.3)
            continue
        for hit in hits:
            src = hit.get('_source', {})
            acc = (src.get('adsh') or hit.get('_id', '').split(':')[0]).strip()
            if not acc or acc in seen_acc: continue
            acc_clean = acc.replace('-', '')
            ciks = [str(int(acc.split('-')[0]))] + [str(int(c)) for c in (src.get('ciks') or [])]
            idx = None
            for cik in dict.fromkeys(ciks):
                try:
                    idx = edgar_fetch(f'https://www.sec.gov/Archives/edgar/data/{cik}/{acc_clean}/index.json')
                    if idx: break
                except: pass
                time.sleep(0.1)
            if not idx: continue
            items = idx.get('directory', {}).get('item', [])
            xml_item = next((f for f in items if f.get('type')=='4' and f['name'].endswith('.xml')), None) or \
                       next((f for f in items if f['name'].endswith('.xml') and 'xsd' not in f['name']), None)
            if not xml_item: continue
            xml = get_xml(f'https://www.sec.gov/Archives/edgar/data/{cik}/{acc_clean}/{xml_item["name"]}')
            if not xml: continue
            for t in parse_form4(xml, acc, src.get('file_date', date)):
                if t['accession'] not in seen_acc:
                    seen_acc.add(t['accession'])
                    all_trades.append(t)
            time.sleep(0.05)
        time.sleep(0.5)
    except Exception as e:
        time.sleep(1)
        continue

trades = sorted(all_trades, key=lambda x: (-x['signalScore'], -x['value']))[:60]

if trades:
    with open('/tmp/insider_trades.json', 'w') as f:
        json.dump(trades, f)
    print(f'ok:{len(trades)}')
else:
    print('empty:0')
PYEOF
  )
  echo "  [Tracker] 本机 EDGAR 抓取: $INSIDER_RESULT" >> "$LOG_FILE"

  if echo "$INSIDER_RESULT" | grep -q "^ok:"; then
    cd "$SCRIPT_DIR" && "$NPX" wrangler kv key put --remote "tracker:insider:latest" \
      --path /tmp/insider_trades.json --namespace-id "$KV_ID" >> "$LOG_FILE" 2>&1
    "$NPX" wrangler kv key put --remote "tracker:insider:date" \
      "$(date +%Y-%m-%d)" --namespace-id "$KV_ID" >> "$LOG_FILE" 2>&1
    echo "  [Tracker] KV 写入完成" >> "$LOG_FILE"
  else
    echo "  [Tracker] ⚠ 无新数据，保留旧 KV 数据" >> "$LOG_FILE"
  fi

  # 内部人卖出（扫描 S/D 交易码，同样 5 个交易日窗口）
  INSIDER_SELLS_RESULT=$(gtimeout 900 "$PYTHON" - <<'PYEOF' 2>/dev/null
import json, re, urllib.request, datetime, time, sys

KV_ID   = 'a19249b2148042b38f7830b98b6f58aa'
SEC_UA  = 'QuantEdge research contact@quantedgefund.com'
MIN_VAL = 50_000
LIMIT   = 100
WINDOW  = 5

def business_days_back(n):
    dates, d = [], datetime.date.today()
    while len(dates) < n:
        if d.weekday() < 5:
            dates.append(d.isoformat())
        d -= datetime.timedelta(days=1)
    return dates

def edgar_fetch(url, retries=2):
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': SEC_UA, 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except:
            if attempt < retries: time.sleep(1.5)
            else: raise

def get_xml(url, retries=1):
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': SEC_UA})
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.read().decode('utf-8', errors='replace')
        except:
            if attempt < retries: time.sleep(1)
            else: return None

def parse_form4_sells(xml, accession, file_date):
    def get(tag, scope=None):
        s = scope or xml
        m = re.search(rf'<{tag}[^>]*>([\s\S]*?)</{tag}>', s, re.I)
        if not m: return ''
        inner = m.group(1)
        v = re.search(r'<value>\s*([^<]*)\s*</value>', inner, re.I)
        return (v.group(1) if v else re.sub(r'<[^>]*>', '', inner)).strip()

    ticker  = get('issuerTradingSymbol').upper()
    company = get('issuerName')
    owner   = get('rptOwnerName')
    is_off  = bool(re.search(r'<isOfficer>\s*(1|true)\s*</isOfficer>', xml, re.I))
    is_dir  = bool(re.search(r'<isDirector>\s*(1|true)\s*</isDirector>', xml, re.I))
    title   = get('officerTitle') or ('Director' if is_dir else 'Insider')

    if not ticker or len(ticker) > 6 or not company:
        return []

    trades = []
    for block in re.finditer(r'<nonDerivativeTransaction>([\s\S]*?)</nonDerivativeTransaction>', xml):
        tx = block.group(1)
        tg = lambda tag: get(tag, tx)
        code = tg('transactionCode')
        # S = 开放市场卖出, D = 处置（行权后卖出）
        if code not in ('S', 'D'): continue
        disp = tg('transactionAcquiredDisposedCode')
        if disp != 'D': continue  # 确保是减持方向
        shares = float(tg('transactionShares').replace(',', '') or 0)
        price  = float(tg('transactionPricePerShare').replace(',', '') or 0)
        if not shares or not price: continue
        value = round(shares * price)
        if value < MIN_VAL: continue
        tx_date = tg('transactionDate') or file_date
        trades.append({
            'ticker': ticker, 'company': company, 'owner': owner,
            'title': title, 'isOfficer': is_off, 'isDirector': is_dir,
            'shares': round(shares), 'price': round(price, 2), 'value': value,
            'txDate': tx_date, 'fileDate': file_date,
            'txCode': code, 'accession': accession,
        })
    return trades

all_sells = []
seen_acc  = set()

for date in business_days_back(WINDOW):
    try:
        url  = f'https://efts.sec.gov/LATEST/search-index?forms=4&dateRange=custom&startdt={date}&enddt={date}&_size={LIMIT}'
        data = edgar_fetch(url)
        hits = data.get('hits', {}).get('hits', [])[:LIMIT]
        if not hits:
            time.sleep(0.3)
            continue
        for hit in hits:
            src = hit.get('_source', {})
            acc = (src.get('adsh') or hit.get('_id', '').split(':')[0]).strip()
            if not acc or acc in seen_acc: continue
            acc_clean = acc.replace('-', '')
            ciks = [str(int(acc.split('-')[0]))] + [str(int(c)) for c in (src.get('ciks') or [])]
            idx = None
            for cik in dict.fromkeys(ciks):
                try:
                    idx = edgar_fetch(f'https://www.sec.gov/Archives/edgar/data/{cik}/{acc_clean}/index.json')
                    if idx: break
                except: pass
                time.sleep(0.1)
            if not idx: continue
            items = idx.get('directory', {}).get('item', [])
            xml_item = next((f for f in items if f.get('type')=='4' and f['name'].endswith('.xml')), None) or \
                       next((f for f in items if f['name'].endswith('.xml') and 'xsd' not in f['name']), None)
            if not xml_item: continue
            xml = get_xml(f'https://www.sec.gov/Archives/edgar/data/{cik}/{acc_clean}/{xml_item["name"]}')
            if not xml: continue
            for t in parse_form4_sells(xml, acc, src.get('file_date', date)):
                if t['accession'] not in seen_acc:
                    seen_acc.add(t['accession'])
                    all_sells.append(t)
            time.sleep(0.05)
        time.sleep(0.5)
    except:
        time.sleep(1)
        continue

sells = sorted(all_sells, key=lambda x: -x['value'])[:60]

if sells:
    with open('/tmp/insider_sells.json', 'w') as f:
        json.dump(sells, f)
    print(f'ok:{len(sells)}')
else:
    print('empty:0')
PYEOF
  )
  echo "  [Tracker] 内幕卖出抓取: $INSIDER_SELLS_RESULT" >> "$LOG_FILE"

  if echo "$INSIDER_SELLS_RESULT" | grep -q "^ok:"; then
    cd "$SCRIPT_DIR" && "$NPX" wrangler kv key put --remote "tracker:insider:sells:latest" \
      --path /tmp/insider_sells.json --namespace-id "$KV_ID" >> "$LOG_FILE" 2>&1
    "$NPX" wrangler kv key put --remote "tracker:insider:sells:date" \
      "$(date +%Y-%m-%d)" --namespace-id "$KV_ID" >> "$LOG_FILE" 2>&1
    echo "  [Tracker] 卖出 KV 写入完成" >> "$LOG_FILE"
  else
    echo "  [Tracker] ⚠ 无卖出数据，保留旧 KV 数据" >> "$LOG_FILE"
  fi

  # 国会交易（Capitol Trades，通过 CF Worker API 抓取，无需本机 Python）
  CONGRESS_RESP=$(curl -s -X POST \
    "https://www.quantedgefund.com/api/admin/refresh-congress" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    -d '{}' --max-time 120)
  echo "  [Congress] 结果: $CONGRESS_RESP" >> "$LOG_FILE"
  if echo "$CONGRESS_RESP" | grep -q '"ok":true'; then
    echo "  [Congress] KV 写入完成" >> "$LOG_FILE"
  else
    echo "  [Congress] ⚠ 抓取失败，保留旧数据" >> "$LOG_FILE"
  fi

  # 聪明钱本周收益率（yfinance 批量下载，60秒总超时兜底）
  SMART_PERF=$(gtimeout 90 "$PYTHON" - <<'PYEOF' 2>/dev/null || echo '[]'
import json, subprocess, sys, os, datetime, signal
try:
    import yfinance as yf
except ImportError:
    print('[]'); sys.exit(0)

SCRIPT_DIR = os.environ.get('SCRIPT_DIR', '/Users/10026259/Desktop/Futu Portfolio Optimizer V2')
KV_ID      = 'a19249b2148042b38f7830b98b6f58aa'
NPX        = os.environ.get('NPX_BIN', 'npx')

def wrangler_get(key):
    r = subprocess.run(
        [NPX, 'wrangler', 'kv', 'key', 'get', '--remote', key, '--namespace-id', KV_ID],
        capture_output=True, text=True, cwd=SCRIPT_DIR, timeout=30,
        env={**os.environ, 'npm_config_cache': '/tmp/npm-cache'}
    )
    try: return json.loads(r.stdout)
    except: return None

# 内部人：从本次运行已生成的 /tmp 文件读取
try:
    with open('/tmp/insider_trades.json') as f: insider = json.load(f)
except: insider = []

# 国会：从 KV 读取
congress = wrangler_get('tracker:congress:latest') or []

cutoff = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()

tickers = {}
for t in insider:
    tk = t.get('ticker','')
    if t.get('txDate','') >= cutoff and tk and tk != 'NONE':
        tickers.setdefault(tk, set()).add('insider')
for t in congress:
    tk = t.get('ticker','')
    if t.get('txDate','') >= cutoff and t.get('txType') == 'buy' and tk:
        tickers.setdefault(tk, set()).add('congress')

if not tickers: print('[]'); sys.exit(0)

today  = datetime.date.today()
monday = today - datetime.timedelta(days=today.weekday())
ticker_list = list(tickers.keys())[:25]

# 批量下载（一次请求替代 N 次循环，更快更稳）
def _timeout_handler(signum, frame): raise TimeoutError()
signal.signal(signal.SIGALRM, _timeout_handler)
signal.alarm(60)
try:
    raw = yf.download(
        ticker_list, start=monday.strftime('%Y-%m-%d'),
        interval='1d', auto_adjust=True, progress=False
    )
    signal.alarm(0)
except Exception:
    signal.alarm(0)
    print('[]'); sys.exit(0)

# 提取每个 ticker 的收盘价序列
closes_map = {}
try:
    close_df = raw['Close'] if 'Close' in raw.columns else raw.xs('Close', axis=1, level=0)
    for tk in ticker_list:
        if tk in close_df.columns:
            closes_map[tk] = close_df[tk].dropna()
except Exception:
    # 单 ticker 时 columns 无 MultiIndex
    try:
        closes_map[ticker_list[0]] = raw['Close'].dropna()
    except Exception: pass

result = []
for ticker, sources in tickers.items():
    closes = closes_map.get(ticker)
    if closes is None or len(closes) < 1: continue
    try:
        start_p = float(closes.iloc[0])
        end_p   = float(closes.iloc[-1])
        if start_p <= 0: continue
        ret = (end_p - start_p) / start_p
        result.append({
            'ticker':  ticker,
            'ret':     round(ret, 4),
            'retPct':  round(ret * 100, 2),
            'price':   round(end_p, 2),
            'sources': sorted(sources),
        })
    except: pass

result.sort(key=lambda x: -x['ret'])
print(json.dumps(result))
PYEOF
  )
  N_PERF=$(echo "$SMART_PERF" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d))' 2>/dev/null || echo '?')
  echo "  [SmartMoney] 本周表现计算完成：${N_PERF} 条" >> "$LOG_FILE"
  if echo "$SMART_PERF" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if isinstance(d,list) and len(d)>0 else 1)' 2>/dev/null; then
    echo "$SMART_PERF" > /tmp/smartmoney_perf.json
    cd "$SCRIPT_DIR" && "$NPX" wrangler kv key put --remote "tracker:smartmoney:weekly_perf" \
      --path /tmp/smartmoney_perf.json --namespace-id "$KV_ID" >> "$LOG_FILE" 2>&1
    echo "  [SmartMoney] KV 写入完成" >> "$LOG_FILE"
  fi

  echo "  [Tracker] 刷新完成  |  $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
  echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
fi

# ── 资金流向追踪（ETF 净流量 + CFTC COT）────────────────────────────────────
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  资金流向追踪  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"
gtimeout 180 "$PYTHON" "$SCRIPT_DIR/flow_tracker.py" >> "$LOG_FILE" 2>&1
[ $? -eq 124 ] && echo "  ⚠ 资金流向超时（>180s），已终止" >> "$LOG_FILE"
if [[ -f /tmp/flows_data.json ]]; then
  cd "$SCRIPT_DIR" && "$NPX" wrangler kv key put --remote "tracker:flows:latest" \
    --path /tmp/flows_data.json --namespace-id "$KV_ID" >> "$LOG_FILE" 2>&1
  echo "  [资金流向] KV写入完成" >> "$LOG_FILE"
else
  echo "  [资金流向] 输出文件未生成，跳过KV写入" >> "$LOG_FILE"
fi

# ── CME 期货未平仓量（日频 T+0）────────────────────────────────────────────────
echo "" >> "$LOG_FILE"
{
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  CME OI扫描  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"
gtimeout 120 "$PYTHON" "$SCRIPT_DIR/cme_oi_push.py" >> "$LOG_FILE" 2>&1
[ $? -eq 124 ] && echo "  ⚠ CME OI超时（>120s），已终止" >> "$LOG_FILE"

# ── 市场情绪 ──────────────────────────────────────────────────────────────────
echo "" >> "$LOG_FILE"
echo "  [市场情绪] 开始..." >> "$LOG_FILE"
gtimeout 120 "$PYTHON" "$SCRIPT_DIR/market_sentiment.py" >> "$LOG_FILE" 2>&1
[ $? -eq 124 ] && echo "  ⚠ 市场情绪超时（>120s），已终止" >> "$LOG_FILE"
if [[ -f /tmp/sentiment_data.json ]]; then
  "$NPX" wrangler kv key put --remote "tracker:sentiment:latest" \
    --path /tmp/sentiment_data.json --namespace-id "$KV_ID" >> "$LOG_FILE" 2>&1
  echo "  [市场情绪] KV写入完成" >> "$LOG_FILE"
else
  echo "  [市场情绪] 输出文件未生成，跳过KV写入" >> "$LOG_FILE"
fi
echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"

# ── 宏观事件日历推送 KV ─────────────────────────────────────────────────────
echo "" >> "$LOG_FILE"
echo "  [宏观日历] 开始..." >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  export CLOUDFLARE_API_TOKEN="$_CF_TOKEN_BACKUP"
fi
gtimeout 30 "$PYTHON" "$SCRIPT_DIR/macro_calendar.py" >> "$LOG_FILE" 2>&1
[ $? -eq 124 ] && echo "  ⚠ 宏观日历超时（>30s），已终止" >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  unset CLOUDFLARE_API_TOKEN
fi
echo "  [宏观日历] 完成: $(date '+%H:%M:%S')" >> "$LOG_FILE"

# ── 期权链异动信号推送 KV ──────────────────────────────────────────────────
echo "" >> "$LOG_FILE"
echo "  [期权信号] 开始..." >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  export CLOUDFLARE_API_TOKEN="$_CF_TOKEN_BACKUP"
fi
gtimeout 180 "$PYTHON" "$SCRIPT_DIR/options_signal_push.py" >> "$LOG_FILE" 2>&1
[ $? -eq 124 ] && echo "  ⚠ 期权信号超时（>180s），已终止" >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  unset CLOUDFLARE_API_TOKEN
fi
echo "  [期权信号] 完成: $(date '+%H:%M:%S')" >> "$LOG_FILE"

# ── 先部署网站，再发邮件 ───────────────────────────────────────────────────
# 保证用户收到邮件并点击 dashboard 链接时，看到的是当日最新数据
# 注意：CLOUDFLARE_API_TOKEN 仅用于 KV push（Python 侧已完成），
#       Pages 部署需用 wrangler OAuth 登录态，因此部署前先取消 token。
NPX="/usr/local/bin/npx"
export npm_config_cache=/tmp/npm-cache
{
  echo ""
  echo "  [Deploy] 推送到 CF Pages（先于邮件）..."
} >> "$LOG_FILE"

# CI 环境用 token 认证 Pages deploy，无需 unset；本地用 OAuth，需 unset
if [[ -z "$CI" ]]; then
  _CF_TOKEN_BACKUP="$CLOUDFLARE_API_TOKEN"
  unset CLOUDFLARE_API_TOKEN
fi

# ── 部署前检查 Functions JS（语法 + 未定义引用）─────────────────────────────
_CF_GLOBALS="Response,Request,fetch,crypto,URL,URLSearchParams,Headers,FormData"
_CF_GLOBALS="$_CF_GLOBALS,btoa,atob,console,caches,setTimeout,clearTimeout"
_CF_GLOBALS="$_CF_GLOBALS,TextEncoder,TextDecoder,ReadableStream,WritableStream,TransformStream,structuredClone"

JS_CHECK_FAIL=0
if ! cd "$SCRIPT_DIR" && npm_config_cache=/tmp/npm-cache "$NPX" eslint@8 functions/ \
    --ext .js --env es2022 \
    --parser-options "sourceType:module" \
    --rule '{"no-undef":"error","no-unused-vars":"off"}' \
    --global "$_CF_GLOBALS" \
    >> "$LOG_FILE" 2>&1; then
  echo "  [Deploy] ⚠ ESLint 检查未通过（含未定义引用），中止部署" >> "$LOG_FILE"
  JS_CHECK_FAIL=1
else
  echo "  [Deploy] ✓ ESLint 检查通过" >> "$LOG_FILE"
fi

if [ "$JS_CHECK_FAIL" -ne 0 ]; then
  DEPLOY_EXIT=1
else

cd "$SCRIPT_DIR" && "$NPX" wrangler pages deploy website \
  --project-name futu-portfolio-optimizer \
  --commit-dirty=true \
  --commit-message="daily deploy $(date +%Y-%m-%d)" \
  >> "$LOG_FILE" 2>&1
DEPLOY_EXIT=$?

fi  # end JS_CHECK_FAIL else

{
  echo "  [Deploy] 退出码: $DEPLOY_EXIT  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

# ── 数据质量检查：验证今日 signal 文件存在 + run_date 匹配 + SPY 权重 ≥ 2% ──
DATA_OK=1
if [ "$EXIT_CODE" -eq 0 ] && [ -n "$ADMIN_SECRET" ]; then
  QUALITY_RESULT=$(SCRIPT_DIR="$SCRIPT_DIR" "$PYTHON" - <<'PYEOF' 2>/dev/null || echo "fail:python_error"
import json, os, glob
from datetime import datetime, timedelta
# 找最新的 signal 文件（允许跨午夜场景：昨日信号在今日凌晨发邮件）
sig_dir = os.path.join(os.environ.get('SCRIPT_DIR', '/Users/10026259/Desktop/Futu Portfolio Optimizer V2'), 'delivery/tier2_pro')
files = sorted(glob.glob(f'{sig_dir}/signal_????????.json'), reverse=True)
if not files:
    print('fail:signal_file_missing(no signal files found)')
else:
    sig = files[0]
    d = json.load(open(sig))
    file_date = d.get('run_date', '')
    today = datetime.now().strftime('%Y-%m-%d')
    yesterday = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    if file_date not in (today, yesterday):
        print(f'fail:date_too_old(file={file_date},today={today})')
    else:
        positions = d.get('positions', {})
        cash = float(positions.get('CASH', 0))
        total_invested = sum(float(v) for k, v in positions.items() if k != 'CASH')
        n_pos = len([k for k in positions if k != 'CASH'])
        if cash >= 1.0:
            print(f'fail:all_cash(cash={cash:.4f})')
        elif total_invested < 0.30:
            print(f'fail:invested_too_low({total_invested:.4f})')
        else:
            spy = float(positions.get('SPY', 0))
            print(f'ok:invested={total_invested:.4f},n={n_pos},spy={spy:.4f},date={file_date}')
PYEOF
  )
  if echo "$QUALITY_RESULT" | grep -q "^ok:"; then
    echo "  [质检] ✓ 数据正常（${QUALITY_RESULT}）" >> "$LOG_FILE"
  else
    DATA_OK=0
    {
      echo ""
      echo "  [质检] ⚠ 质检未通过（${QUALITY_RESULT}），跳过日报邮件，发管理员告警"
    } >> "$LOG_FILE"
    QUALITY_BODY=$("$PYTHON" -c "
import json
print(json.dumps({'exit_code':1,'failed_step':'data_quality_check',
  'run_date':'$(date +%Y-%m-%d)',
  'log_tail':'质检失败: $QUALITY_RESULT，日报邮件已跳过'}))" 2>/dev/null \
      || echo '{"exit_code":1,"failed_step":"data_quality_check","log_tail":"quality check failed"}')
    curl -s -X POST "https://www.quantedgefund.com/api/admin/send-failure-email" \
      -H "Authorization: Bearer $ADMIN_SECRET" \
      -H "Content-Type: application/json" \
      --max-time 30 -d "$QUALITY_BODY" >> "$LOG_FILE" 2>&1
  fi
fi

# ── MA200 综合入场信号推送 KV ──────────────────────────────────────────
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  MA200 综合信号  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

if [ "$EXIT_CODE" -eq 0 ]; then
  # 重新加载 token（本地：从备份恢复；CI：token 始终存在，无需恢复）
  if [[ -z "$CI" ]]; then
    export CLOUDFLARE_API_TOKEN="$_CF_TOKEN_BACKUP"
  fi
  gtimeout 120 "$PYTHON" "$SCRIPT_DIR/sp500_signal_push.py" >> "$LOG_FILE" 2>&1
  MA200_EXIT=$?
  [ "$MA200_EXIT" -eq 124 ] && echo "  ⚠ MA200 信号超时（>120s），已终止" >> "$LOG_FILE"
  echo "  [MA200] 信号推送退出码: $MA200_EXIT" >> "$LOG_FILE"

  # ── 板块轮动推送（MA200 成功后接着跑）─────────────────────────────────────
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  板块轮动扫描  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
  gtimeout 120 "$PYTHON" "$SCRIPT_DIR/sector_rotation_push.py" >> "$LOG_FILE" 2>&1
  SECTOR_EXIT=$?
  [ "$SECTOR_EXIT" -eq 124 ] && echo "  ⚠ 板块轮动超时（>120s），已终止" >> "$LOG_FILE"
  echo "  [Sectors] 推送退出码: $SECTOR_EXIT" >> "$LOG_FILE"

  if [[ -z "$CI" ]]; then
    unset CLOUDFLARE_API_TOKEN
  fi
else
  echo "  [MA200] 主任务失败，跳过信号推送" >> "$LOG_FILE"
fi

# ── Short Squeeze 扫描推送 KV ────────────────────────────────────
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  Short Squeeze 扫描  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  export CLOUDFLARE_API_TOKEN="$_CF_TOKEN_BACKUP"
fi
gtimeout 600 "$PYTHON" "$SCRIPT_DIR/short_squeeze_push.py" >> "$LOG_FILE" 2>&1
SQUEEZE_EXIT=$?
[ "$SQUEEZE_EXIT" -eq 124 ] && echo "  ⚠ Short Squeeze 超时（>600s），已终止" >> "$LOG_FILE"
echo "  [Squeeze] 推送退出码: $SQUEEZE_EXIT" >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  unset CLOUDFLARE_API_TOKEN
fi

# ── 信号事后追踪（读历史 + 写历史 + 计算 45天前信号表现）──────────────────────
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  信号追踪  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  export CLOUDFLARE_API_TOKEN="$_CF_TOKEN_BACKUP"
fi
gtimeout 120 "$PYTHON" "$SCRIPT_DIR/signal_tracker.py" >> "$LOG_FILE" 2>&1
SIG_TRACK_EXIT=$?
[ "$SIG_TRACK_EXIT" -eq 124 ] && echo "  ⚠ 信号追踪超时（>120s），已终止" >> "$LOG_FILE"
echo "  [信号追踪] 退出码: $SIG_TRACK_EXIT" >> "$LOG_FILE"
if [[ -z "$CI" ]]; then
  unset CLOUDFLARE_API_TOKEN
fi

# 每日仪表盘邮件（在部署成功后发送，确保用户点链接时网站已更新）
{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  每日仪表盘邮件  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

if [ "$EXIT_CODE" -eq 0 ] && [ -n "$ADMIN_SECRET" ] && [ "$DATA_OK" -eq 1 ]; then
  DAILY_EMAIL_RESP=$(curl -s -X POST "https://www.quantedgefund.com/api/admin/send-daily-emails" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    -d '{}' --max-time 30)
  echo "  [P5b] 每日仪表盘邮件: $DAILY_EMAIL_RESP" >> "$LOG_FILE"

  # sent>0 或 already_sent_today 均视为成功，写 done flag 防止重复执行
  _SENT=$(echo "$DAILY_EMAIL_RESP" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('sent',0))" 2>/dev/null || echo "0")
  _NOTE=$(echo "$DAILY_EMAIL_RESP" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('note',''))" 2>/dev/null || echo "")
  if [[ "$_SENT" =~ ^[0-9]+$ ]] && [ "$_SENT" -gt 0 ]; then
    touch "$_DONE_FLAG"
    echo "  [P5b] ✓ 已标记今日完成（${_DONE_FLAG}）" >> "$LOG_FILE"
  elif [ "$_NOTE" = "already_sent_today" ]; then
    touch "$_DONE_FLAG"
    echo "  [P5b] ✓ CI 已发送，本地跳过（${_DONE_FLAG}）" >> "$LOG_FILE"
  else
    echo "  [P5b] ⚠ sent=0，发送告警..." >> "$LOG_FILE"
    _FAIL_BODY=$(python3 -c "import json; print(json.dumps({'exit_code':0,'failed_step':'send-daily-emails','run_date':'$(date +%Y-%m-%d)','log_tail':'sent=0，邮件未实际发出。响应: $DAILY_EMAIL_RESP'}))" 2>/dev/null \
      || echo '{"exit_code":0,"failed_step":"send-daily-emails","log_tail":"sent=0"}')
    curl -s -X POST "https://www.quantedgefund.com/api/admin/send-failure-email" \
      -H "Authorization: Bearer $ADMIN_SECRET" \
      -H "Content-Type: application/json" \
      --max-time 30 -d "$_FAIL_BODY" >> "$LOG_FILE" 2>&1
  fi
else
  if [ "$EXIT_CODE" -ne 0 ]; then
    echo "  [P5b] 主任务失败（退出码=$EXIT_CODE），跳过日报邮件" >> "$LOG_FILE"
  elif [ "$DATA_OK" -ne 1 ]; then
    echo "  [P5b] 数据质检未通过，跳过日报邮件" >> "$LOG_FILE"
  else
    echo "  [P5b] ADMIN_SECRET 未设置，跳过每日仪表盘邮件" >> "$LOG_FILE"
  fi
fi

# ── 故障告警（仅主任务失败时触发）────────────────────────────────────────────
# 每日邮件推送由 tier_delivery.py 内部的 _call_send_daily_emails() 完成。
# Shell 层只负责：主任务失败时向管理员发送故障通知。
# 从本地 .env.local 加载 ADMIN_SECRET（launchd 不读 ~/.zshrc）
if [ -f "$SCRIPT_DIR/.env.local" ]; then
  # shellcheck disable=SC1090
  source "$SCRIPT_DIR/.env.local"
fi

{
  echo ""
  echo "════════════════════════════════════════════════════════════════════════"
  echo "  故障检查  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
  echo "════════════════════════════════════════════════════════════════════════"
} >> "$LOG_FILE"

if [ -z "$ADMIN_SECRET" ]; then
  echo "  [告警] 跳过：ADMIN_SECRET 未设置（请在 .env.local 中配置）" >> "$LOG_FILE"
elif [ "$EXIT_CODE" -ne 0 ]; then
  # ── 主任务失败：发送故障通知给管理员 ──────────────────────────
  echo "  [告警] 主任务失败（退出码=$EXIT_CODE），发送管理员告警..." >> "$LOG_FILE"
  FAIL_BODY=$("$PYTHON" -c "
import json, sys
with open('$LOG_FILE') as f:
    tail = ''.join(f.readlines()[-20:])
print(json.dumps({
    'exit_code': $EXIT_CODE,
    'failed_step': 'daily_record.py',
    'run_date': '$(date +%Y-%m-%d)',
    'log_tail': tail,
}))
" 2>/dev/null || echo '{"exit_code":1,"failed_step":"daily_record.py","log_tail":"JSON build failed"}')
  FAIL_RESP=$(curl -s -X POST "https://www.quantedgefund.com/api/admin/send-failure-email" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    --max-time 30 \
    -d "$FAIL_BODY")
  echo "  [告警] 管理员告警结果: $FAIL_RESP  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
else
  echo "  [告警] 主任务成功，无需告警。每日邮件由 tier_delivery.py 处理。" >> "$LOG_FILE"
fi

# ── 部署失败单独告警（主任务成功但网站未更新）──────────────────
if [ "$DEPLOY_EXIT" -ne 0 ] && [ "$EXIT_CODE" -eq 0 ] && [ -n "$ADMIN_SECRET" ]; then
  echo "  [告警] CF Pages 部署失败（退出码=$DEPLOY_EXIT），发送告警..." >> "$LOG_FILE"
  DEPLOY_BODY=$("$PYTHON" -c "
import json
with open('$LOG_FILE') as f:
    tail = ''.join(f.readlines()[-20:])
print(json.dumps({
    'exit_code': $DEPLOY_EXIT,
    'failed_step': 'wrangler pages deploy',
    'run_date': '$(date +%Y-%m-%d)',
    'log_tail': tail,
}))
" 2>/dev/null || echo '{"exit_code":1,"failed_step":"wrangler pages deploy","log_tail":"JSON build failed"}')
  DEPLOY_RESP=$(curl -s -X POST "https://www.quantedgefund.com/api/admin/send-failure-email" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    --max-time 30 \
    -d "$DEPLOY_BODY")
  echo "  [告警] 部署告警结果: $DEPLOY_RESP  |  结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
fi

echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"

# ── 每月1号：自动发送上月度绩效报告（仅 Pro 用户）──────────────────────────
_TODAY_DAY=$(date +%d)
if [[ "$_TODAY_DAY" == "01" ]] && [ -n "$ADMIN_SECRET" ]; then
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  月度绩效报告  运行时间: $(date '+%Y-%m-%d %H:%M:%S')  [每月1号自动触发，报告上月数据]"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
  MONTHLY_RESP=$(curl -s -X POST \
    "https://www.quantedgefund.com/api/admin/send-monthly-report" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    -d '{}' --max-time 120)
  echo "  [月报] 结果: $MONTHLY_RESP" >> "$LOG_FILE"
  echo "  [月报] 结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
  echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"

  # MA200 历史回测（每月1号重跑，约5min）
  {
    echo ""
    echo "  [MA200回测] 开始更新历史回测数据..."
  } >> "$LOG_FILE"
  gtimeout 300 "$PYTHON" "$SCRIPT_DIR/ma200_backtest.py" >> "$LOG_FILE" 2>&1
  echo "  [MA200回测] 结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
fi

# ── 季度月：Guru 持仓刷新（13F 仅在季末后45天内更新，1/2/3/6/9/12月才刷新）────
_GURU_MONTH=$(date +%m)
if [[ "$_GURU_MONTH" =~ ^(01|02|03|06|09|12)$ ]] && [ -n "$ADMIN_SECRET" ]; then
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  Guru 持仓刷新（季度月 $_GURU_MONTH）  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
  GURU_RESP=$(curl -s -X POST \
    "https://www.quantedgefund.com/api/admin/refresh-guru" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    -d '{}' --max-time 120)
  echo "  [Guru] 结果: $GURU_RESP" >> "$LOG_FILE"
  echo "  [Guru] 结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
  echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
elif [ -n "$ADMIN_SECRET" ]; then
  echo "  [Guru] 非季度月（$_GURU_MONTH 月），跳过刷新" >> "$LOG_FILE"
fi

# ── 每日：Pro 到期提醒（7天 / 3天 / 1天窗口，KV 去重）──────────────────────────
if [ -n "$ADMIN_SECRET" ]; then
  {
    echo ""
    echo "════════════════════════════════════════════════════════════════════════"
    echo "  Pro 到期提醒  运行时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "════════════════════════════════════════════════════════════════════════"
  } >> "$LOG_FILE"
  EXPIRY_RESP=$(curl -s -X POST \
    "https://www.quantedgefund.com/api/admin/send-expiry-reminders" \
    -H "Authorization: Bearer $ADMIN_SECRET" \
    -H "Content-Type: application/json" \
    -d '{}' --max-time 60)
  echo "  [到期提醒] 结果: $EXPIRY_RESP" >> "$LOG_FILE"
  echo "  [到期提醒] 结束时间: $(date '+%Y-%m-%d %H:%M:%S')" >> "$LOG_FILE"
  echo "════════════════════════════════════════════════════════════════════════" >> "$LOG_FILE"
fi

# ── 数据新鲜度检查 ─────────────────────────────────────────────────────────
# insider/congress：超 3 天告警（每日更新）
# guru：季度月（1/2/3/6/9/12）超 3 天告警；非季度月故意不刷新，超 80 天才告警（季度间隔约90天）
if [ -n "$ADMIN_SECRET" ]; then
  _TODAY=$(date +%Y-%m-%d)
  _MONTH=$(date +%m)
  _STALE_LIST=""
  for _KV_KEY in "tracker:congress:date" "tracker:insider:date" "tracker:guru:date"; do
    _DATE_VAL=$(npx wrangler kv key get --remote "$_KV_KEY" \
      --namespace-id=a19249b2148042b38f7830b98b6f58aa 2>/dev/null | tr -d '"' | tr -d "'" | xargs)
    if [[ -z "$_DATE_VAL" || ! "$_DATE_VAL" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then continue; fi
    _DAYS_OLD=$(( ( $(date -j -f "%Y-%m-%d" "$_TODAY" +%s 2>/dev/null || date -d "$_TODAY" +%s) \
                  - $(date -j -f "%Y-%m-%d" "$_DATE_VAL" +%s 2>/dev/null || date -d "$_DATE_VAL" +%s) ) / 86400 ))
    # Guru 在非季度月（4/5/7/8/10/11月）故意跳过刷新，放宽到 80 天阈值（季度更新间隔约90天）
    if [[ "$_KV_KEY" == "tracker:guru:date" ]] && [[ "$_MONTH" =~ ^(04|05|07|08|10|11)$ ]]; then
      _THRESHOLD=80
    else
      _THRESHOLD=3
    fi
    if [[ $_DAYS_OLD -gt $_THRESHOLD ]]; then
      _STALE_LIST="${_STALE_LIST}${_KV_KEY}: ${_DATE_VAL} (${_DAYS_OLD}天前)\\n"
    fi
  done

  if [[ -n "$_STALE_LIST" ]]; then
    echo "  [新鲜度告警] 发现过期数据，正在发送告警..." >> "$LOG_FILE"
    _STALE_BODY=$(printf '{"exit_code":0,"failed_step":"数据新鲜度告警","run_date":"%s","log_tail":"以下 KV 数据超过3天未更新：\\n%s"}' "$_TODAY" "$_STALE_LIST")
    curl -s -X POST "https://www.quantedgefund.com/api/admin/send-failure-email" \
      -H "Authorization: Bearer $ADMIN_SECRET" \
      -H "Content-Type: application/json" \
      -d "$_STALE_BODY" >> "$LOG_FILE" 2>&1
    echo "  [新鲜度告警] 告警已发送: $_STALE_LIST" >> "$LOG_FILE"
  else
    echo "  [新鲜度] 所有数据均在3天内更新，无告警" >> "$LOG_FILE"
  fi
fi

# 释放 caffeinate，允许系统恢复正常休眠策略
kill $_CAFFEINATE_PID 2>/dev/null

exit $EXIT_CODE

