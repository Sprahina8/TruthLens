# TruthLens 真理镜头

面向论文作者的稿件审查、双文对照和论文查重工作台。查重率只反映本次实际参与比对的资料，供作者自查。

## 本地运行

使用 Windows x64 和 Python 3.14，在项目根目录创建并激活虚拟环境后运行

~~~powershell
python -m pip install -r requirements.txt
python -m pip install --no-deps -r requirements-local.txt
python install_local_model.py
python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8502
~~~

访问 http://127.0.0.1:8502 。在线审查可在侧栏配置密钥。部署者可设置环境变量 TRUTHLENS_CONTACT_EMAIL 启用咨询入口。请勿把密钥或私人联系方式写进代码。

可从完整作品 ZIP 的 source 复制 .chinese-text、.journal-cache、.local-nlp 至项目根目录，复现随包文库和离线模型。文库、安装包、评审文档、AI 对话节选和视频单独随参赛包提供。

## 版本说明

本分支继承公开仓库的 7 次原始提交。后续提交按模块归档，时间为实际整理时间。独立工作目录中的开发过程没有逐次提交，归档记录无法还原全部开发历史。为保护隐私，本版移除了旧版日志和历史申报材料。

[国赛模拟样稿与对照图片](docs/national/examples/)
