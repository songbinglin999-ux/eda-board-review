# 跨会话版本核对

先定位实际参赛仓库，确认 `origin` 是 [eda-board-review](https://github.com/songbinglin999-ux/eda-board-review)。`REVIEW_REPO` 为该仓库的本地路径，`SKILL_DIR` 为准备交给适配器的实际目录。优先使用本机已核验的用户级安装。未安装时可直接使用下方校验过的仓库目录。检查包装脚本内是否再次设置了路径。

```sh
export SKILL_DIR="${CODEX_HOME:-$HOME/.codex}/skills/eda-board-review"
git -C "$REVIEW_REPO" remote get-url origin
git -C "$REVIEW_REPO" fetch origin refs/heads/main:refs/remotes/origin/main &&
MAIN_SHA=$(git -C "$REVIEW_REPO" rev-parse refs/remotes/origin/main) &&
python3 "$REVIEW_REPO/skills/eda-board-review/scripts/check_version.py" \
  --repo "$REVIEW_REPO" --commit "$MAIN_SHA" --skill-dir "$SKILL_DIR"
```

- 在可信的新版本中运行检查器，不能从旧版目录调用旧检查器自证。检查器离线读取本轮已获取的提交，对照 Git 中的脚本、说明和参考文件逐个比对实际内容。它不联网、不切换分支、不更新安装。使用前核对参照仓库自身的改动。
- 仅在返回 0 时将实际目录和本轮核对的完整提交号记入结果。1 表示文件有差异，2 表示命令或输入有误，3 表示参照版本待核。没有联网或获取失败时注明本次只能验证本地副本，不能宣称已确认远端最新版。
- 安装目录或项目缓存落后时，保留历史副本。改用与本次提交一致的干净检出目录，显式设置并导出 `SKILL_DIR`，再次运行同一检查，确认项目适配器继承它。可用 `git -C "$REVIEW_REPO" worktree add --detach "$NEW_DIR" "$MAIN_SHA"` 在新路径检出该提交，随后设置 `export SKILL_DIR="$NEW_DIR/skills/eda-board-review"`。记录路径供本次复现，下一次开始时重新核验。
- 旧项目即使使用了新版目录也可能只执行原生 DRC、接口和清单。检查本轮报告中是否实际出现 `pad_holes`、适用的焊接区及热孔报告，以及 [DFM 联合验收](dfm-closure.md) 的各域结果和退出码。缺哪项补跑哪项，使用本轮新报告路径，避免把旧文件算作本轮结果。
- 改版或复用物料时，另查[改版报告](revision.md)是否有本次 `last_build`、`changes`、`supply`、`variant` 和 `hold`。包装脚本未运行时直接调用 `revision.py`，保留退出码。
