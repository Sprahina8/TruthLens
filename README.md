# TruthLens 真理镜头

基于 Streamlit 和 OpenAI Responses API 的中文文章逻辑审查原型。

## 当前功能

- 输入文章，检查表述矛盾、数字冲突、论据不足和推理漏洞。
- 输出审查结论和疑似问题数量；每项问题分别展示类型、原文引用、原因解释和修改建议。
- 检查引用是否与原文逐字匹配，未匹配时提醒复核。
- 在当前页面会话中保留结果；文章修改后提示重新审查，避免混用旧结果。
- 在侧栏输入密钥，并对缺失或明显不完整的密钥给出提示。
- API 失败时显示经过密钥脱敏的诊断信息。

当前审查由模型完成；尚未接入外部事实检索或独立的 Python 数值校验，结果需人工复核。

## 本地运行（Windows PowerShell）

本机基线环境：Python 3.14.7、Streamlit 1.67.0、OpenAI SDK 3.49.0。依赖记录见 requirements.txt；新环境安装尚未单独复测。

```powershell
cd D:\TruthLens
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

浏览器打开终端显示的本地地址，通常是 http://localhost:8501。
在左侧密码输入框填写完整 OpenAI API Key，然后粘贴文章并点击“开始智能审查”。密钥不写入项目文件。

也可以使用启动进程的 OPENAI_API_KEY 环境变量。`.env.example` 仅说明变量名称；当前程序不会自动加载 `.env` 文件。
需要可访问 OpenAI API 的网络及有权调用 gpt-4.1-mini 的 API 账户，调用可能产生费用。

## 手动验收示例

输入：共有10人参加测试，其中8人通过，因此通过率为90%。

预期：指出通过率应为80%，引用原文并给出修改建议。
旧版文本输出已使用该示例完成一次真实调用验证。新版结构化展示已加入离线模拟测试，仍需在页面上进行真实 API 验收。模型输出措辞可能变化，该案例不代表整体准确率。

## 离线测试

```powershell
python -m unittest discover -s tests -v
```

测试使用模拟 API 返回值，不使用真实密钥，不产生 API 费用，验证结果展示、空结果、引用不匹配、拒绝/不完整响应及旧结果处理。它不衡量模型的真实判断质量或账户的接口权限。

结构化字段在 review.py 定义，按 [OpenAI 官方结构化输出文档](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses) 接入 Responses API。

## 开发过程记录

见 docs/development-log.md。从当前可运行版本开始保存真实 Git 历史，之后按独立功能和修复分别提交。
