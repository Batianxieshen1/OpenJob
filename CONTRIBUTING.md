# 贡献指南（Contributing to OpenJob）

感谢你关注并愿意改进 OpenJob！无论是修复一个 Bug、适配招聘平台变更后的选择器、优化前端交互体验，还是补充文档与测试，都非常欢迎。

---

## 🛡️ 不可妥协的红线（PR 拒绝清单）

OpenJob 的核心定位是**本地优先、人工确认制**的个人求职效率工作台。以下类型的 PR 将被直接拒绝：

- ❌ **绕过人工确认环节**：任何自动发招呼语、自动投递、自动发简历、自动回复 HR 的开关或快捷绕过路径；
- ❌ **绕过事实防编造护栏**：允许将 JD、模板占位词或未验证内容混入用户真实履历事实；
- ❌ **提高默认频率或弱化风控**：缩短默认冷却间隔、扩大默认时间窗、突破页面硬上限或引入攻防对抗手段；
- ❌ **上传用户数据至第三方服务**：除用户主动配置的 AI 模型 API 外，不允许添加任何遥测、统计上报或云端同步。

---

## 🎯 最受欢迎的贡献方向

- **招聘平台选择器维护**：BOSS 直聘 / 智联招聘 / 前程无忧页面改版后的 DOM 选择器适配；
- **缺陷修复与回归测试**：附上复现步骤与最小单元测试；
- **前端体验与无障碍优化**：遵守原生 `<dialog>`、键盘导航、明暗双主题（晨刊 / 绛夜）与 360–1280px 零水平溢出规范；
- **文档与本地化改进**：让新用户 3 分钟跑通工作台。

---

## 🏗️ 仓库代码组织速览

- `src/openjob/collection/`：多平台采集、搜索流 + 推荐页与公司/HR 画像；
- `src/openjob/ai/`：五维评分、招呼语生成、事实防编造护栏与 JD 定制简历引擎；
- `src/openjob/web/server.py`：Bottle 应用入口、后台任务运行器、本地安全与 Gzip 中间件；
- `src/openjob/web/routes/`：全站 101 条 API 路由按 7 大领域拆分（`config` / `diagnostics` / `inbox` / `jobs` / `resume` / `stats` / `workbench`），通过 `register(app, srv)` 统一注册以保持测试 patch 兼容；
- `src/openjob/web/frontend/`：React 18 + TypeScript + Vite + Tailwind，零新增依赖前端单测（`node:test` + `esbuild`）。

---

## 💻 本地开发与提交前必跑检查

```bash
# 1. 安装 Python 开发依赖
pip install -e ".[dev]"

# 2. 运行 Python 测试与 CI 同款静态检查
python -m pytest -q
ruff check --select E9,F63,F7,F82 src/ tests/

# 3. 安装前端依赖、跑单元测试与构建产物
cd src/openjob/web/frontend
npm ci
npm test
npm run build
```

若改动涉及页面布局、弹窗、主题或交互，请额外运行多视口无头浏览器 UI 验收（需先在另一个终端启动 `openjob web`）：

```bash
cd src/openjob/web/frontend
node scripts/ui-acceptance.cjs
```

---

## 🚀 提交 Issue 与 Pull Request

- **Bug 报告**：请使用 [Bug 报告模板](.github/ISSUE_TEMPLATE/bug_report.md)，建议附带 `openjob doctor` 体检结果或**脱敏诊断包**；
- **选择器失效**：请使用 [选择器失效模板](.github/ISSUE_TEMPLATE/selector_broken.md)；
- **功能建议**：请使用 [功能建议模板](.github/ISSUE_TEMPLATE/feature_request.md)；
- **安全漏洞**：请勿公开提 Issue，参阅 [SECURITY.md](SECURITY.md) 私密反馈。

### PR 流程
1. Fork 本仓库并基于 `main` 创建语义化分支（如 `feat/xxx`、`fix/xxx`、`docs/xxx`）；
2. 按 [PR 模板](.github/PULL_REQUEST_TEMPLATE.md) 填写变更动机、测试结果，界面改动建议附改前/改后对比截图；
3. 确认未误提交 `config.yaml`、`data/`、个人简历、API Key 或浏览器 Profile；
4. 等待 GitHub Actions 全量 CI（Python 3.11/3.12 + 前端单测与构建 + 32 项多端 UI 验收）全绿后进入 Review。
