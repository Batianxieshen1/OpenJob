<div align="center">

# OpenJob

### 本地优先的 AI 求职工作台 · AI 只建议，你拍板

把「**找岗位 → 去重评分 → 按 JD 定制简历 → 人工确认投递 → HR 回复跟进 → 求职周报复盘**」串成一条完全运行在你自己电脑上的透明工作流。

[![CI](https://github.com/Batianxieshen1/OpenJob/actions/workflows/ci.yml/badge.svg)](https://github.com/Batianxieshen1/OpenJob/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/Batianxieshen1/OpenJob?color=c23a28)](https://github.com/Batianxieshen1/OpenJob/releases/latest)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Frontend](https://img.shields.io/badge/UI-React%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)](src/openjob/web/frontend)
[![License](https://img.shields.io/badge/License-MIT-2ea44f)](LICENSE)
[![Stars](https://img.shields.io/github/stars/Batianxieshen1/OpenJob?style=social)](https://github.com/Batianxieshen1/OpenJob/stargazers)

[**🌐 在线互动宣传页**](https://batianxieshen1.github.io/OpenJob/) · [**📖 产品与使用指南**](docs/product-guide.md) · [**🚀 3 分钟快速上手**](#-3-分钟快速上手) · [**🛡️ 安全与风控守则**](docs/risk-guide.md) · [**📝 更新日志**](CHANGELOG.md)

<br />

![OpenJob 工作台总览（晨刊主题）](docs/img/workbench-day.jpg)

<sub>默认统一展示「晨刊暖纸」日间主题 · 支持一键切换「绛夜深色」· 全部数据存本机 SQLite · 支持 Chrome &amp; Microsoft Edge</sub>

</div>

---

## ✨ 为什么选择 OpenJob？

集中求职时，最耗神的往往不是面试本身，而是**每天重复刷岗位、反复改同一份简历、翻聊天记录找 HR 回复**；但另一方面，无人值守的「全自动海投脚本」又极其危险——乱编简历经历、群发低匹配垃圾招呼语、触发平台封号。

OpenJob 选择了第三条路：**把所有重复劳动交给本机自动化，把每一次判断和对外发送权100% 留给你。**

| 对比维度 | 传统手动刷招聘 | 无人值守海投脚本 | **OpenJob（本地确认制工作台）** |
| --- | --- | --- | --- |
| **找岗与去重** | 每天人工翻页，重复刷到旧岗 | 盲目猛抓，极易触发风控 | 搜索流 + 推荐页双通道自动入库去重，带公司 Logo 与 HR 画像，单日硬上限护航 |
| **匹配判断** | 凭眼缘看 JD，容易漏掉关键缺口 | 简单关键词匹配，海投乱撞 | **AI 五维可解释评分**（附理由/缺口 + 弱迁移封顶 + 黑名单/一票否决词） |
| **简历定制** | 手动改 Word，排版越改越乱 | 无定制，或大模型胡编乱造 | **零虚构按 JD 逐块改写**：字符级 Diff 高亮、行内微调实时预览、排版零损伤单页 `.docx` |
| **对外发送安全** | 慢但可控 | 自动群发，封号与社死风险极高 | **代码级不可绕过的人工确认闸门** + 四层发送守卫 + 时间窗/随机间隔风控 |
| **投后跟进与复盘** | 聊完就忘，难统计回复率 | 发完即止，无投后闭环 | 回复工作台一站式关联/约面/Offer、**求职周报（可归档 Obsidian）**、招呼语回复率洞察 |
| **数据与隐私** | 分散在各个招聘网站 | 常需上传简历/账号到第三方云 | **100% 本地优先**：SQLite、简历、素材库、API Key 全留在你自己的电脑 |

> [!TIP]
> 如果你正在准备**春招 / 秋招 / 社招跳槽**，可以先点个右上角 **⭐ Star** 收藏，需要时 3 分钟即可在本机跑起整套工作台。

---

## 📸 界面一览

> 以下展示均为内置虚构演示数据，非真实在招岗位；你也可以直接打开 [**在线互动宣传页**](https://batianxieshen1.github.io/OpenJob/) 亲自体验「一条岗位如何通过五维评分与四层确认闸门」。

**主流程一图看完**（工作台 → 岗位池 → 双栏确认 → 简历 Diff → 求职周报 → 系统体检）：

![OpenJob 主流程演示](docs/img/demo-flow.gif)

<table>
  <tr>
    <td width="50%" align="center">
      <b>岗位池 · 快捷视角与自定义筛选视图</b><br />
      <img src="docs/img/job-pool.jpg" alt="岗位池" />
      <sub>内置高频场景视角，支持自定义保存筛选；公司画像、HR 活跃度与双来源徽标一目了然</sub>
    </td>
    <td width="50%" align="center">
      <b>投递确认 · 宽屏双栏沉浸分拣台</b><br />
      <img src="docs/img/confirm-queue.jpg" alt="投递确认双栏分拣" />
      <sub>左列表 + 右吸顶完整 JD/评分依据，支持 <code>J/K/Space/A/R</code> 零弹窗键盘高速拍板</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <b>定制简历 · 字符级行内 Diff 与实时预览</b><br />
      <img src="docs/img/resume-workbench.jpg" alt="定制简历工作台" />
      <sub>一页字数预算提醒、单块行内微调与一键还原 AI 改写，右侧所见即所得实时合成预览</sub>
    </td>
    <td width="50%" align="center">
      <b>市场分析 · 城市 / 薪资 / 技能全维画像</b><br />
      <img src="docs/img/market-analysis.jpg" alt="市场分析" />
      <sub>随每轮采集自动更新主流薪资段、城市分布、学历门槛与高频技能词云</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <b>求职周报 · 漏斗环比与 Obsidian 一键归档</b><br />
      <img src="docs/img/weekly-report.jpg" alt="求职周报" />
      <sub>本地数据库直出可对账周报、队列健康与待办清单，确认后一键写入 Markdown 归档</sub>
    </td>
    <td width="50%" align="center">
      <b>监测执行 · 九项一键体检与 SSE 实时日志</b><br />
      <img src="docs/img/monitor-doctor.jpg" alt="系统一键体检" />
      <sub>可视化 <code>openjob doctor</code> 体检卡片 + 脱敏诊断包一键下载 + 任务 SSE 实时日志流</sub>
    </td>
  </tr>
</table>

<details>
  <summary><b>🌓 点击展开：晨刊（日间）/ 绛夜（夜间）双主题对照预览</b></summary>
  <br />
  <table>
    <tr>
      <td width="50%" align="center">
        <b>晨刊 · 日间暖纸主题</b><br />
        <img src="docs/img/workbench-day.jpg" alt="工作台晨刊主题" />
      </td>
      <td width="50%" align="center">
        <b>绛夜 · 夜间深色主题</b><br />
        <img src="docs/img/workbench-night.jpg" alt="工作台绛夜主题" />
      </td>
    </tr>
  </table>
</details>

---

## 🧩 全链路核心能力

### 1. 🔍 双通道智能采集与岗位池管理
- **搜索流 + 推荐页双通道**：按关键词 × 城市自动翻页采集，可选开启 BOSS 个性化推荐页（默认关闭，重复岗位不占候选额度）；支持目标公司清单定向猎捕。
- **公司与招聘者画像**：采集时顺路落盘公司 Logo、简介与 HR 姓名/职位/活跃状态，支持存量一键回填（`openjob company-enrich`）。
- **定时采集（不外发、不补跑）**：工作台存活期间可按时短暂执行「采集 + AI 评分」；错过时段、浏览器断开或风控锁生效自动跳过。
- **高效筛选体系**：内置 5 个高频场景视角，支持将任意筛选组合保存为本地自定义视图，并支持 XLSX / CSV 导出与软删除回收站。

### 2. 🎯 可解释 AI 五维评分
- **透明评分模型**：职责匹配 `40` / 可迁移证据 `25` / 硬性要求 `15` / 工具与行业 `10` / 实际可行性 `10`，每条评分都写明优势与缺口。
- **防虚高护栏**：核心职责缺少直接证据触发**弱迁移封顶**；命中公司黑名单或 JD 一票否决词在评分前即跳过。
- **纯文本零风控损耗**：评分阶段零页面访问，不消耗任何平台浏览额度。

### 3. ⚡ 沉浸式人工确认与效率键盘流
- **双栏沉浸分拣台**：宽屏左列表 + 右吸顶完整 JD、评分依据与招呼语编辑区，配合 **`J / K / Space / Enter / A / R`** 键盘快捷键高速审核。
- **全站 `Ctrl+K` / `Cmd+K` 快捷指令面板**：支持页面跳转、主题切换、实时搜索岗位，一键直达周报、招呼语洞察与系统体检。
- **全局任务进度胶囊 + SSE 实时日志**：离开工作台时自动浮现运行状态，随时弹窗查看带级别高亮与关键词过滤的实时任务日志流。

### 4. 📄 零虚构 JD 定制简历与素材库
- **多方向底稿 + 智能 Excel 素材库**：上传多份一页式 Word 底稿自动匹配方向；支持标准模板或**智能识别导入你现有的任意 Excel 素材表**（自动找表头、映射字段、预览确认）。
- **字符级行内 Diff + 行内微调**：增删词级高亮、一页字数预算微条、支持每块直接「微调 / 还原 AI 改写」，右侧**所见即所得实时合成预览**并一键复制全文。
- **排版零损伤 + 编造拦截**：固定区（照片 / 栏目标题 / 联系方式）白名单锁定，新增底稿与素材库之外的经历/数字会被事实护栏自动拦截。

### 5. 📬 投后闭环、回复工作台与复盘洞察
- **回复工作台一站式处理 + 约面准备卡**：顶部场景筛选（全部 / 疑似面试 / 待关联 / 已关联）、未匹配会话自动预填公司名关联、可微调 AI 回复草稿（**只复制到剪贴板，绝不自动外发**）、卡片内一键标记「约面试 / 收到 Offer / HR 不合适」；针对进入面试的岗位可一键打开 **「约面准备卡」**（60 秒开场提纲、高频追问、缺口防守与高质量反问，支持笔记保存与一键复制 Markdown 归档 Obsidian）。
- **求职周报 & 招呼语洞察**：在市场分析页一键切换「市场画像 / 求职周报 / 招呼语洞察」，直观复盘漏斗环比、归档 Markdown / Obsidian 笔记，并按字数与结尾句式对比 HR 回复率（明示「相关 ≠ 因果」）。
- **双主题开机仪式感 & 每日晨刊寄语**：支持「晨刊暖纸 / 绛夜深墨」双主题自适应开机画面，内置 6 时段问候与 36 句每日轮换求职寄语，可在配置页开关或自定义自己的每日寄语，按 `Ctrl+K` 随时重播。

### 6. 🛠️ 工程级稳定性与本地安全
- **双浏览器引擎**：原生支持 **Chrome 与 Microsoft Edge**（专用 Profile 隔离，互不覆盖日常登录态），可在工作台随时切换并检测连接。
- **可视化系统体检**：监测页内置 `openjob doctor` 九项体检（浏览器 / AI / 配置 / 数据库完整性 / 磁盘 / 备份 / 风控锁 / 定时任务 / 公司画像）与**脱敏诊断包 `.zip`** 一键导出。
- **纵深本地防护**：仅监听本机回环并启用 `Host / Origin` 跨站写请求校验、Windows 端口独占（`SO_EXCLUSIVEADDRUSE`）防静默冲突、每日自动 SQLite 在线备份与坏备份拒恢复保护。

---

## 🧠 系统架构与安全闸门

```mermaid
flowchart LR
    A["专用浏览器 (Chrome / Edge CDP)"] -->|搜索流 / 推荐页| B["采集与去重引擎"]
    B -->|写入本地 SQLite| C[("本地数据层 data/openjob.db")]
    C -->|纯文本 JD + 脱敏素材| D["AI 五维评分 & JD 定制简历引擎"]
    D -->|过线岗位 + 事实校验通过| E{{"🛑 人工确认闸门 (代码级不可绕过)"}}
    E -->|人工放行 / 键盘拍板| F["四层守卫风控发送器"]
    F -->|时间窗 · 每日上限 · 随机冷却| A
    A -->|回复监测回流| G["回复工作台 & 求职周报 / 市场洞察"]
    G --> C
```

---

## 🚀 3 分钟快速上手

> **环境要求**：Python `3.10+` · Google Chrome 或 Microsoft Edge（任选其一）· 一个 AI 服务 API Key（默认 DeepSeek，同时兼容豆包、Claude / Anthropic 及任意 OpenAI 兼容接口）。

```bash
# 1. 克隆仓库并安装依赖
git clone https://github.com/Batianxieshen1/OpenJob.git
cd OpenJob
pip install -e .

# 🎁 想先 3 秒零门槛试玩？无需 API Key 或浏览器，直接启动离线演示模式：
openjob web --demo

# 2. 正式使用：运行交互式配置向导（API Key 仅保存在本地 config.yaml）
python scripts/setup.py

# 3. 启动本地 Web 工作台
openjob web
# 浏览器访问 http://127.0.0.1:8686
```

### 首次运行 3 步检查
1. **启动专用调试浏览器**（登录你的招聘平台账号，与日常浏览器 Profile 完全隔离）：
   - **Windows 一键启动（推荐）**：直接运行 `scripts\windows\start_openjob.ps1 -Browser Auto`（也支持 `-Browser Chrome` / `-Browser Edge`，详见 [Windows 启动器指南](docs/windows-launcher.md)）。
   - **手动命令启动**（关闭同浏览器其他窗口后运行其一）：
     ```bash
     chrome --remote-debugging-port=9222 --user-data-dir="%LOCALAPPDATA%\OpenJobChrome"
     # 或
     msedge --remote-debugging-port=9222 --user-data-dir="%LOCALAPPDATA%\OpenJobEdge"
     ```
2. **完成基础三项配置**：打开工作台 **配置页**（内置页内搜索框与 10 分区快捷目录），上传一页式简历底稿（推荐 `.docx`）、核对关键词与城市、测试 AI 连接。
3. **先小步验证，再放行投递**：建议先用 1–2 个关键词跑 1 页「单独采集 + 自动评分」，在工作台检查岗位、评分理由与定制简历效果满意后，再进入 **投递确认** 拍板放行。

<details>
<summary><b>⚙️ 展开查看：常用配置项说明与 Excel 简历素材库导入方式</b></summary>

#### 常用配置（`config.yaml`，支持工作台可视化编辑与页内搜索）

| 配置项 | 说明 |
| --- | --- |
| `search.keywords / cities` | 采集关键词与目标城市 |
| `profile.recruitment_type` | `campus`（实习/校招）/ `experienced`（正式社招）/ `both` |
| `scoring.threshold` | AI 评分过线阈值（默认 `71`） |
| `ai.service / api_key` | AI 服务商与密钥（支持环境变量 `DEEPSEEK_API_KEY` 等，界面一律掩码脱敏） |
| `browser.engine` | `auto`（默认优先 Chrome）/ `chrome` / `edge` |
| `throttle.daily_limit / send_windows` | 每日投递硬上限与允许发送时间窗 |
| `collection_schedule.*` | 工作台存活期间定时「采集 + AI 评分」（不自动发送、不补跑） |
| `profile.weekly_report_dir` | 求职周报归档目录（可直接指向本地 Obsidian 笔记库） |

完整注释见 [config.example.yaml](config.example.yaml)，全功能操作手册见 [产品与使用指南](docs/product-guide.md)。

#### 📚 简历素材库（零虚构改写的数据底座）
- **路径一（标准模板）**：在 **配置页 → 简历素材库** 下载 `.xlsx` 模板，按 `id / type / title / description` 填写真实项目、奖项与技能证据后上传。
- **路径二（智能导入自己的 Excel）**：直接上传你已有的 `.xlsx` 整理表，系统自动识别表头行与字段映射、展示缺失行号预览，**人工二次确认后才写入正式库**；`source`、`notes` 等备注字段绝不发送给 AI。

</details>

---

## ⚖️ 平台能力边界（做不到的也写清楚）

OpenJob 的「多平台」不等于所有平台都能一键自动投递，各平台支持边界公开透明：

| 平台 | 岗位采集 | AI 五维评分 | 招呼语生成 | 人工确认后自动化发送 | HR 回复监听 |
| --- | :---: | :---: | :---: | :---: | :---: |
| **BOSS 直聘** | ✅ 支持 | ✅ 支持 | ✅ 支持 | ✅ 支持（必须人工确认） | ✅ 支持 |
| **智联招聘** | ✅ 支持 | ✅ 支持 | ✅ 支持 | ❌ 不支持（提供原链手动投） | ❌ 不支持 |
| **前程无忧** | ✅ 支持 | ✅ 支持 | ✅ 支持 | ❌ 不支持（提供原链手动投） | ❌ 不支持 |

---

## 🔒 安全、隐私与风控铁律

> [!IMPORTANT]
> **请在使用前阅读安全边界与 [风控守则](docs/risk-guide.md)。**

- **人工确认铁律**：打招呼、发定制简历、回复 HR，任何对外发送动作都必须经人工确认，代码层面不存在自动绕过路径；回复工作台草稿严格「只复制、不自动发」。
- **四层发送守卫**：事实来源门槛 → 发送前二次复检 → 平台链接合法性校验 → 单日页面额度与风控冷却锁，宁可慢、绝不激进。
- **数据完全本地自持**：SQLite 数据库、简历、素材库、运行日志均保存在本地 `data/`（已列入 `.gitignore`），零云端同步；脱敏诊断包默认剔除一切密钥、联系方式与个人文件。
- **本地服务安全**：默认仅监听 `127.0.0.1`，内置本地 `Host` 与跨站写请求 `Origin/Referer` 防护，阻止恶意网页跨站触发本地接口。
- **风险告知**：自动化操作招聘平台存在账号风控或封禁风险，请自行评估、控制每日强度并遵守目标平台服务条款。

---

## 🏗️ 项目架构与质量保障

<details>
<summary><b>📂 展开查看：模块化目录结构与本地测试命令</b></summary>

```text
OpenJob/
├── src/openjob/
│   ├── collection/           # 多平台采集（BOSS / 智联 / 51job）、推荐页与公司画像
│   ├── ai/                   # 五维评分、招呼语生成、事实护栏、JD 定制简历引擎
│   ├── executor/             # 确认式投递执行器与风控节流
│   ├── browser/              # Chrome / Edge CDP 自动化运行时与诊断
│   ├── web/
│   │   ├── server.py         # Bottle 入口、后台任务引擎、本地安全与 Gzip 中间件
│   │   ├── security.py       # 本机 Host / Origin 跨站防护
│   │   ├── routes/           # 7 大领域路由模块：config / diagnostics / inbox / jobs / resume / stats / workbench
│   │   └── frontend/         # React 18 + Vite + TypeScript + Tailwind + 零依赖 node:test 单测
│   ├── db.py                 # SQLite 存储层（schema 版本号 + 在线备份 + 迁移保护）
│   ├── diagnostics.py        # openjob doctor 九项系统体检与脱敏诊断包
│   └── weekly_report.py      # 求职周报聚合与 Markdown 渲染归档
├── scripts/                  # setup.py 配置向导、Windows 一键启动器
├── tests/                    # Python 自动化测试与端到端冒烟测试
├── landing/                  # GitHub Pages 互动宣传页
└── docs/                     # 产品指南、风控守则、架构契约与规划归档
```

#### 运行全套自动化验证
```bash
# Python 后端测试与静态检查
python -m pytest -q
ruff check --select E9,F63,F7,F82 src/

# 前端单元测试（零新增依赖 node:test + esbuild）与生产构建
cd src/openjob/web/frontend
npm test && npm run build
```

</details>

- **持续集成门禁（GitHub Actions）**：每次提交自动执行 Python 3.11 / 3.12 测试与覆盖率门禁、`ruff` 静态检查、前端 `tsc` + 单元测试 + Vite 构建，以及 **32 项多视口（360–1280px）浅/深色无头浏览器 UI 验收**。

---

## 🗺️ Roadmap

- [x] **双通道采集与公司画像**：BOSS 搜索流 + 推荐页双来源留档、公司 Logo/简介与 HR 画像
- [x] **投后闭环与回复工作台**：HR 回复自动回流、场景筛选、人工关联、可编辑草稿与约面/Offer 终态流转
- [x] **沉浸式高效审阅**：确认队列宽屏双栏键盘分拣、`Ctrl+K` 快捷指令、简历字符级行内 Diff + 微调实时预览
- [x] **复盘洞察与自诊断**：市场画像、求职周报（支持 Obsidian 归档）、招呼语风格对比、可视化九项系统体检与 SSE 实时日志
- [x] **双浏览器与工程模块化**：支持 Chrome / Edge 切换，后端 101 条路由彻底按 7 大领域模块解耦
- [ ] **定时预生成定制简历**：为高分过线岗位自动在本地预生成可审阅的定制简历草稿
- [ ] **面试复盘笔记联动**：面试阶段岗位关联面经记录与准备清单，无缝归档至本地知识库
- [ ] **评分权重自适应参考**：结合真实「投递 → 回复 → 约面」转化数据，给出五维评分权重调优建议

---

## ❓ 常见问题

<details>
<summary><b>会被招聘平台封号吗？</b></summary>

OpenJob 内置保守的风控节奏（单日页面硬上限、发送时间窗、随机冷却、随机休息日与人工逐条确认），但任何浏览器自动化操作都存在平台风控风险，请自行评估并控制使用强度，详见 [风控守则](docs/risk-guide.md)。
</details>

<details>
<summary><b>支持哪些 AI 模型？费用高吗？</b></summary>

默认支持 DeepSeek，同时兼容豆包 / 火山方舟、Claude / Anthropic 及任意 OpenAI 兼容接口（`ai.service` / `ai.base_url` 可配）。工作台首页自带「AI 用量环」，实时统计每日调用次数、Token 消耗与估算费用，清晰透明。
</details>

<details>
<summary><b>我的简历和 API Key 会上传到云端吗？</b></summary>

不会。岗位、简历、素材库、SQLite 数据库与配置全部保存在本地目录；唯一外发请求是你自己配置的 AI 模型 API 调用，且发送给 AI 的简历/素材上下文会自动剔除电话、邮箱与私有备注。
</details>

<details>
<summary><b>为什么投递前必须人工确认？能改成全自动海投吗？</b></summary>

不能——这是有意坚持的产品底线而非技术限制。求职是高利害动作，每一条发给 HR 的消息都应经过你的眼睛，代码层面不提供绕过人工确认的开关。
</details>

---

## 🤝 参与贡献 & 支持项目

- 欢迎提交 Issue 与 PR，详见 [CONTRIBUTING.md](CONTRIBUTING.md)；若遇到招聘平台改版导致选择器失效，欢迎使用 [selector_broken 模板](.github/ISSUE_TEMPLATE/selector_broken.md) 反馈。
- 如果 OpenJob 帮你省下了每天刷岗位、改简历的时间，欢迎点击右上角 **⭐ Star** 支持一下，也欢迎分享给正在找工作的朋友！

---

<div align="center">

**[MIT License](LICENSE)** © OpenJob Contributors · 更多作品与札记 → **[蓝纸 · 造物与札记](https://batianxieshen1.github.io/blog/)**

</div>
