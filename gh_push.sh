#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────
# gh_push.sh — 通过 GitHub API 推送文件，绕过企业网络 git push 限制
# 用法：bash gh_push.sh <文件1> [文件2] ... [-m "commit message"]
# 示例：bash gh_push.sh run_daily_v2.sh .github/workflows/daily.yml -m "fix: xxx"
# ─────────────────────────────────────────────────────────────────

REPO="LunaMask88/futu-portfolio-optimizer-v2"
BRANCH="main"

# 解析参数：最后两个参数如果是 -m "message" 则提取
FILES=()
MSG=""
args=("$@")
i=0
while [[ $i -lt ${#args[@]} ]]; do
  if [[ "${args[$i]}" == "-m" ]]; then
    MSG="${args[$((i+1))]}"
    i=$((i+2))
  else
    FILES+=("${args[$i]}")
    i=$((i+1))
  fi
done

if [[ ${#FILES[@]} -eq 0 ]]; then
  echo "用法: bash gh_push.sh <文件1> [文件2] ... [-m \"commit message\"]"
  exit 1
fi

if [[ -z "$MSG" ]]; then
  MSG="chore: update ${FILES[*]}"
fi

# 推送每个文件
SUCCESS=0
FAIL=0
for FILE in "${FILES[@]}"; do
  if [[ ! -f "$FILE" ]]; then
    echo "❌ 文件不存在: $FILE"
    FAIL=$((FAIL+1))
    continue
  fi

  echo -n "  推送 $FILE ... "

  SHA=$(gh api "repos/$REPO/contents/$FILE" --jq .sha 2>/dev/null)
  if [[ -z "$SHA" ]]; then
    echo "❌ 获取 SHA 失败（文件在远端不存在？）"
    FAIL=$((FAIL+1))
    continue
  fi

  RESULT=$(gh api "repos/$REPO/contents/$FILE" \
    --method PUT \
    -f message="$MSG" \
    -f content="$(base64 -i "$FILE")" \
    -f sha="$SHA" \
    -f branch="$BRANCH" \
    --jq .commit.sha 2>&1)

  if [[ ${#RESULT} -eq 40 ]]; then
    echo "✅ ${RESULT:0:7}"
    SUCCESS=$((SUCCESS+1))
  else
    echo "❌ $RESULT"
    FAIL=$((FAIL+1))
  fi
done

echo ""
echo "完成：$SUCCESS 成功 / $FAIL 失败"
