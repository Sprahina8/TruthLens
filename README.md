# TruthLens 真理镜头

中文文章逻辑审查与独立通过率校验工具。桌面端左右对照输入和结果，窄屏自动上下排列。

## 能做什么

- **AI 逻辑审查**：检查表述矛盾、数字冲突、论据不足和推理漏洞，展示原文引用、原因解释与修改建议。
- **独立数值校验**：从支持的完整句式提取人数和通过率，由本地 Python 计算，展示算式；无需密钥或 API 请求。
- **一键示例**：数字冲突、逻辑矛盾、正确文本。切换只填入文章并清除旧结果，不自动请求模型。
- 结果绑定原文，修改文章后隐藏旧结果；引用无法逐字匹配时提醒复核；API 失败时显示脱敏诊断信息。

尚未接入外部事实检索。AI 判断与本地计算分别展示，不合并问题数量；结果不证明文章中的外部事实真实。

## 页面与参赛材料

![TruthLens新版工作台](docs/evidence/ui-refresh/01-home.png)

- [作品介绍与技术报告](docs/submission/TruthLens-report-20261114.pdf)：10页PDF，更新至2026年11月14日。
- [参赛材料入口](docs/submission/README.md)：报告、三组AI协作、复现与截图的对应位置和剩余事项。
- [三组AI协作记录](docs/evidence/ai-collaboration/先读我.md)：结构化审查、独立数值校验、示例与界面交互。

## 快速复现（Windows PowerShell）

### 1. 准备项目与 Python

将完整项目下载或复制到任意文件夹，在 VS Code 中打开该文件夹，再打开终端。终端当前文件夹应包含 `app.py`、`ui.css`、`requirements.txt` 和 `.streamlit/config.toml`。

先检查 Python：

```powershell
python --version
```

本次复现采用 Windows、Python 3.14.7。其他 Python 版本尚未单独验证。若 `python` 命令不可用，请先安装 Python 并重新打开终端，或使用本机有效的 Python 完整路径；项目不要求安装 Miniconda，也不要求放在 D 盘。

### 2. 创建独立环境并安装依赖

在项目根目录运行：

```powershell
python -m venv .venv
$env:PIP_CONFIG_FILE = 'NUL'
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints-windows-py314.txt
.\.venv\Scripts\python.exe -m pip check
```

不需要执行环境激活脚本，因此不需要修改 PowerShell 的脚本执行策略。安装阶段需要联网；安装耗时取决于网络与电脑性能。

`PIP_CONFIG_FILE = 'NUL'` 让当前终端忽略本机的 pip 配置文件，关闭终端后不保留；不会修改用户原有配置。本机验证时发现已有 pip.ini 的编码导致解析失败，因此复现步骤显式排除了这项干扰。若在新终端执行 pip 命令，请先重新设置这一行。

如果下载反复超时，可以改用清华大学 TUNA 的 PyPI 镜像，再执行依赖检查：

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt -c constraints-windows-py314.txt
.\.venv\Scripts\python.exe -m pip check
```

该选项只改变下载源，不修改项目声明的依赖版本，不关闭 HTTPS 校验。本次实测官方源发生断连，备用源的实际结果见复现记录。

`constraints-windows-py314.txt` 固定本次 Windows / Python 3.14 环境验证采用的完整依赖版本。它只约束安装版本，不包含作者机器上的路径。其他平台未单独验证。

### 3. 启动页面

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501
```

保持这个终端运行，浏览器打开 <http://127.0.0.1:8501/>。关闭该终端或按 `Ctrl+C` 会停止服务。若 8501 已占用，可将命令中的端口改为 8502，再打开对应地址。

### 4. 先体验无需密钥的功能

1. 点击 **数字冲突**，再点击 **仅校验数字**。
2. 应显示 `8 ÷ 10 × 100% = 80%`，指出原文 90% 不一致。
3. 点击 **正确文本**，再点击 **仅校验数字**，应显示数值一致。
4. 修改文章后，旧结果会隐藏，需要重新校验。

这一步在依赖安装完成后可以离线运行。未识别支持句式时，程序会明确提示，不能由此推断数字正确。

### 5. 可选：启用真实 AI 审查

展开左上角侧栏，在 **连接设置** 的密码框填写你自己的 OpenAI API Key，然后点击 **开始智能审查**。密钥仅供当前会话使用，不写入代码或文件，不要将其放入录屏、截图或仓库。

当前模型为 `gpt-4.1-mini`，需要能访问 OpenAI API 的网络，以及有权调用该模型和 Responses API 的账户；实际调用可能产生费用。API 失败不会清除本地数值结果。

也可以由启动环境提供 `OPENAI_API_KEY`。侧栏非空输入优先于环境变量。项目中的 `.env.example` 只是变量模板；当前程序**不会自动加载 `.env` 文件**。无需为了运行本地校验而配置密钥。

## 验证与复现记录

### 可选：使用配套离线复现包

若收到 `TruthLens离线复现包-Windows-Python314.zip`，先解压，在包含 `app.py` 和 `wheelhouse` 的目录打开 PowerShell。电脑需已安装 **Windows x64 Python 3.14**（本次验证为 3.14.7）；压缩包不包含 Python 安装程序。

```powershell
python -m venv .venv
$env:PIP_CONFIG_FILE = 'NUL'
.\.venv\Scripts\python.exe -m pip install --no-index --find-links .\wheelhouse -r requirements.txt -c constraints-windows-py314.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501
```

离线包内含本次验证版本的安装包及校验清单，不包含 API 密钥；离线安装和本地数值校验不需要联网，真实 AI 审查仍需联网与自己的密钥。其他 Python 版本或操作系统请使用在线安装步骤，不直接复用该离线包。

### 运行测试

在第二个终端进入相同项目文件夹，运行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

当前共有 **22 项自动测试**。数值测试执行真实计算；AI 相关测试使用模拟响应，不需要真实密钥，不产生 API 费用。测试覆盖数值舍入与边界、异常人数、不支持句式、结果保留和过期处理、一键示例、引用不匹配及失败后的密钥脱敏。

测试不衡量模型真实判断准确率，也不验证账户权限。原有真实 AI 页面验收证据在 `docs/evidence/structured-review/`；新版界面和本地数值验收在 `docs/evidence/ui-refresh/`。

最新独立环境复现过程、实际用时与限制见 `docs/evidence/reproduction/复现记录.md`。安装和启动时间应以实测为准，不将“10分钟复现”当作对所有网络条件的保证。

## 数值校验范围

完整句式示例：`共有N人参加测试，其中M人通过，因此通过率为P%。`

- 支持“共/总计”“参与”“考试/考核”等已定义变体。
- 人数为阿拉伯整数，最多 12 位；百分比最多 6 位小数。
- 按原文百分比的小数位四舍五入，必要时显示近似号。
- 多个完整句子分别计算，不跨句拼接数据。
- 总人数为 0、通过人数超过总人数或百分比大于 100 时提示数据异常。
- 跨句、多个群体混合、近似或否定表述、中文数字及其他比例暂不自动判断。

校验只说明算术关系，不证明人数真实。当前未实现联网查证、文件上传、持久历史或报告下载。

## 项目结构

| 文件 | 职责 |
|---|---|
| `app.py` | 页面、一键示例、会话状态、输入检查、结果展示与诊断脱敏 |
| `review.py` | 审查提示词、结构化字段、Responses API 调用与返回检查 |
| `numeric_check.py` | 限定句式提取、Decimal 计算与舍入 |
| `ui.css`、`.streamlit/config.toml` | 页面样式与默认主题 |
| `requirements.txt` | 直接依赖版本 |
| `constraints-windows-py314.txt` | 本次 Windows / Python 3.14 验证的完整依赖版本约束 |
| `.env.example` | 可选环境变量说明，不包含密钥 |
| `tests/` | 离线自动测试 |
| `docs/` | 开发过程与验收证据 |

## 常见问题

- **找不到 app.py 或 ui.css**：确认下载了完整项目，并在项目根目录运行命令。
- **提示缺少模块**：使用上文 `.venv` 内的 Python 安装和启动，避免把不同环境混用。
- **依赖安装失败**：保留错误信息并检查网络；不要把安装失败当作程序已复现。
- **出现 Configuration file could not be loaded / no section headers**：在当前终端执行 `$env:PIP_CONFIG_FILE = 'NUL'` 后重试，不必删除或修改系统配置文件。
- **页面打不开**：确认启动终端仍在运行，查看它显示的实际端口。当前配置只监听本机，不能直接用手机访问。
- **找不到密钥输入框**：点击页面左上角箭头展开侧栏。
- **API 报错**：先使用本地数值校验确认页面可运行，再检查自己的凭证、账户访问权限和网络。查看脱敏详情时不要主动打印密钥。
- **改了文章但没有结果**：重新点击审查或校验按钮，这是防止旧结论与新文章混用的设计。

## 开发与来源

项目由冯子玥从空项目开始、借助 AI 开发，未基于他人的现成项目改造；截至作者确认时，未公开发表、未获奖。所用第三方库分别遵循其自身许可。

真实开发摘要见 [开发记录](docs/development-log.md)，三组AI协作对话、代码差异和截图已归档，详见 [归档说明](docs/evidence/ai-collaboration/先读我.md)。归档保留所选轮次的全部用户消息和AI对用户回复，范围与缺失证据已注明；开发摘要不替代完整对话。Git历史从实际开始记录的时点保留，不补造早期提交。
