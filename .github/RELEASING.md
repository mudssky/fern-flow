# FernFlow 发版

开发时把面向用户的变化记入根目录 `CHANGELOG.md` 的 `Unreleased`，发布前整理为唯一的 `## [X.Y.Z] - YYYY-MM-DD` 段落，正文使用三级分类和列表。日期按 UTC，版本链接集中放在文末。同步更新 `package.json`、版本链接及 Unreleased 比较链接。不要把 CHANGELOG 放入受管技能目录。

在仓库根目录执行以下只读检查和本地打包，输出路径需尚不存在：

```sh
npm test
tag="v$(node -p 'require("./package.json").version')"
python3 -B scripts/release.py prepare "$tag" "dist-release/$tag"
(cd "dist-release/$tag" && cat notes.md && sha256sum -c SHA256SUMS)
```

获得发布授权后，推送已核对的提交和同名稳定标签。Release 工作流先验证版本和说明、保存附件，再通过 OIDC 发布 npm。仅 npm 成功后，GitHub 作业才会用原产物创建草稿、上传并核对附件、公开 Release。

- **仅 GitHub 步骤失败**：选择 Actions 的 **Re-run failed jobs**，不要重跑已成功的 npm 作业。重试只补齐匹配草稿的缺失附件，已公开且内容一致时不再写入。说明或附件有冲突时先人工核对，不覆盖。
- **历史补发**：只针对已有 `v0.2.0`、`v0.2.1`。从包含完整日志的当前分支执行下列预览，按 npm 的 SHA-512 校验历史原包，不重新打包、不推标签、不发布 npm。

```sh
for tag in v0.2.0 v0.2.1; do
  python3 -B scripts/release.py backfill "$tag" "dist-release/history/$tag"
  (cd "dist-release/history/$tag" && cat notes.md && sha256sum -c SHA256SUMS)
done
```

确认远端标签、说明和摘要并取得补发授权后，依次设置 `tag=v0.2.0`、`tag=v0.2.1`，逐个执行 `python3 -B scripts/release.py publish "$tag" "dist-release/history/$tag"`。补发前脚本会再次下载 npm 原包逐字节核对，拒绝同版本重打包。发布后核对 GitHub Release 正文、下载文件与校验和、Latest 指向和 npm 版本。仅从受信任的工作区运行，凭据通过 GitHub CLI 或 Actions 提供。
