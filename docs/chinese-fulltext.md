# 中文开放论文全文

本机现有 **6,850 篇中文全文，覆盖 22 个方向**，另有 **11,614 条中文期刊摘要**和 **4,369 条预印本与高校机构库摘要**。学科按刊物或会议的主要方向划分。摘要、预印本和全文可能指向同一成果，不能将数量直接相加。实际比对按文献标识合并。

## 第十三阶段新增 617 篇全文

| 来源 | 本轮净增 | 获取与筛选 |
|---|---:|---|
| [中国肺癌杂志](https://pmc.ncbi.nlm.nih.gov/articles/PMC6426740/) | 571 | 重新读取先前下载的 PMC 全文 XML，纳入系统综述和病例报告 |
| [中华血液学杂志](https://pmc.ncbi.nlm.nih.gov/articles/PMC10834878/) | 18 | 同上，沿用正文、语言、许可和撤稿筛查 |
| [东亚人文艺术研究](https://ojs.evidencein.com/index.php/eaha/issue/archive) | 28 | 检查 6 个卷期的授权、作者、DOI 和原刊 PDF。32 份文件中有 4 份未通过页数、空页或题名检查 |

保留原有 6,233 篇，按标识、链接、DOI 和正文去重。新增批次保存在本机 `.chinese-text/s13-*.json.gz`。重建并重新加载索引后，逐篇从规范化正文中段截取 60 个有效字符，617 篇均找回对应来源并完整命中。这个检查只验证已入库片段的可检索性，无法推算陌生稿件的查全率。另用[一篇 9 页原刊 PDF](https://ojs.evidencein.com/index.php/eaha/article/view/106) 验证从读取到检索的流程。

## PDF 与扫描件

在「论文查重」上传 PDF 或 PNG、JPG、JPEG。PDF 每份最多 200 页，PDF 和图片每份最多 32 MB，提取正文上限 20 万字符。其他文件每份最多 8 MB。可在报告的「逐页核对 PDF 识别结果」里选页查看文字，导出报告保留页码、读取范围与漏读提示。未取得任何可读文字时不计算重复率。

PDFium 优先提取文字层，缺少文字或含有较大未覆盖图像时，调用本机 Windows 简体中文 OCR。识别过程在内存中完成。未安装识别组件或缺少语言包时，文字层仍可读，扫描部分会标记出来。OCR 可能读错数字、符号或分栏顺序，请与原件复核。PDF 不用于测量 Word 样式，双文对照按 PDF 提取文本比对，需比较图像内容时另传原图。

识别本身不联网。如需全程离线，在自定义查重勾选「仅用本机资料查重（不联网）」。重新部署时按 `requirements.txt` 安装依赖，另在 Windows 语言选项中安装简体中文光学字符识别。文献库数据需单独保留。

## 第十阶段新增 81 篇全文

| 出处 | 方向 | 新增 | 核验方式 |
|---|---|---:|---|
| [中国计算语言学大会 2021](https://aclanthology.org/volumes/2021.ccl-1/) | 计算语言学 | 54 | 用 ACL BibTeX 对照单篇 PDF 的链接、题名、页数和授权，修正部分 Computer Modern 字体的英文字符错码 |
| [工程科学与实践](https://ojs.evidencein.com/index.php/eesp/issue/archive) | 工程技术 | 20 | 核对原刊第 9、14、17、20 号卷期页面、文章页 CC BY 4.0、DOI、作者和 PDF |
| [环球生命科学研究](https://cn.sgsci.org/life/issue/archive/) | 生命科学 | 7 | 核对第 15、52 号卷期目录、题名、作者和文内 CC BY 4.0 许可 |

77 条会议候选中取得 76 份 PDF，20 份未能确认许可，2 份题名未通过校验。24 份工程 PDF 中另有 4 份未通过元数据校验。仅统计已导入的正文。

### 预印本与高校机构库

在文献中心的「跨库检索」选择来源。自动查重使用本机索引筛查全文和这些摘要。在线接口不可用时，已收录记录仍可在离线查重中参与文字比对。

| 来源 | 本机摘要 | 范围 |
|---|---:|---|
| [ChinaXiv](https://chinaxiv.org/) | 119 | 从学科主页和关联条目抽取的公开样本，其中 96 条含中文。关键词查本机样本，可按 ChinaXiv 编号、DOI 或详情页链接补查单篇 |
| 兰州大学 | 2,902 | OpenAlex 来源 S4406923049 |
| 淡江大学 | 831 | OpenAlex 来源 S4406922698 |
| 中兴大学 | 509 | OpenAlex 来源 S7407064280 |
| 香港理工大学 | 8 | OpenAlex 来源 S4306400205 |
| [台湾大学学术典藏](https://scholars.lib.ntu.edu.tw/) | 不计入本机库 | 由 DSpace 检索接口在线返回含中文的摘要 |

四所高校通过 [OpenAlex](https://openalex.org/) 按机构库来源筛选，核对 Handle 标识及摘要词位。检索结果使用对应大学的原始记录链接。ChinaXiv 的[许可条款](https://chinaxiv.org/user/license.htm?locale=zh_CN)因作品不同而异，本轮未取得可核验的该平台全文。上述来源当前按摘要参与比对，不表示接入了高校的内部学位论文全文。

### 维护

采集与索引分开。将 ChinaXiv 公开详情页保存为 `cxitems/编号.html`，高校 OpenAlex 分页响应保存为 `campus/*.json`，用 `research_archives.build(目录路径, 临时输出路径)` 生成压缩索引源文件，核验后放入 `.journal-cache/research-archives.gz`。单篇 ACL 文件使用 `2021.ccl-1.bib` 和对应的 `2021.ccl-1.编号.pdf`。构建时使用临时目录，检查产物后再合并进 `.chinese-text`。

```powershell
python build_chinese_fulltext.py <论文集目录> --individual-dest <临时全文目录>
python build_chinese_journals.py <期刊文件目录> eesp life --dest <临时全文目录>
python chinese_fulltext.py
```

最后一条命令在数据合并后执行，用于刷新全文、期刊摘要及机构库摘要的指纹索引。

## 第九阶段新增 4,183 篇全文

本轮通过 [PubMed Central 官方接口](https://pmc.ncbi.nlm.nih.gov/tools/developers/) 收录 3,098 篇，另从四种原刊的目录收录 1,085 篇。PMC 链接按出版年份检索，原刊链接按卷期标识列出。各年、各期仅包含通过核验的部分文章。《人文与社会科学学刊》的旧站和新站共用一个刊名，文献中心按刊名同时检索两批记录。

| 刊名 | 方向 | 新增篇数 | 键名 | 出版年份或原刊卷期 |
|---|---|---:|---|---|
| 色谱 | 分析化学 | 797 | chinjchrom | [2021](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Se+Pu%22%5Bjournal%5D+AND+2021%5Bpdat%5D)、[2022](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Se+Pu%22%5Bjournal%5D+AND+2022%5Bpdat%5D)、[2023](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Se+Pu%22%5Bjournal%5D+AND+2023%5Bpdat%5D)、[2024](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Se+Pu%22%5Bjournal%5D+AND+2024%5Bpdat%5D)、[2025](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Se+Pu%22%5Bjournal%5D+AND+2025%5Bpdat%5D)、[2026](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Se+Pu%22%5Bjournal%5D+AND+2026%5Bpdat%5D) |
| 中华血液学杂志 | 血液学 | 1010 | chinjhema | [2021](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhonghua+Xue+Ye+Xue+Za+Zhi%22%5Bjournal%5D+AND+2021%5Bpdat%5D)、[2022](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhonghua+Xue+Ye+Xue+Za+Zhi%22%5Bjournal%5D+AND+2022%5Bpdat%5D)、[2023](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhonghua+Xue+Ye+Xue+Za+Zhi%22%5Bjournal%5D+AND+2023%5Bpdat%5D)、[2024](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhonghua+Xue+Ye+Xue+Za+Zhi%22%5Bjournal%5D+AND+2024%5Bpdat%5D)、[2025](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhonghua+Xue+Ye+Xue+Za+Zhi%22%5Bjournal%5D+AND+2025%5Bpdat%5D)、[2026](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhonghua+Xue+Ye+Xue+Za+Zhi%22%5Bjournal%5D+AND+2026%5Bpdat%5D) |
| 中国肺癌杂志 | 肿瘤学 | 1291 | cjlc | [2010](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2010%5Bpdat%5D)、[2011](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2011%5Bpdat%5D)、[2012](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2012%5Bpdat%5D)、[2013](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2013%5Bpdat%5D)、[2014](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2014%5Bpdat%5D)、[2015](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2015%5Bpdat%5D)、[2016](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2016%5Bpdat%5D)、[2017](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2017%5Bpdat%5D)、[2018](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2018%5Bpdat%5D)、[2019](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2019%5Bpdat%5D)、[2020](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2020%5Bpdat%5D)、[2021](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2021%5Bpdat%5D)、[2022](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2022%5Bpdat%5D)、[2023](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2023%5Bpdat%5D)、[2024](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2024%5Bpdat%5D)、[2025](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2025%5Bpdat%5D)、[2026](https://pmc.ncbi.nlm.nih.gov/search/?term=%22Zhongguo+Fei+Ai+Za+Zhi%22%5Bjournal%5D+AND+2026%5Bpdat%5D) |
| 中国科学与技术学报 | 科学技术 | 383 | cjst | [19](https://ac.wisvora.com/index.php/cjst/issue/view/19)、[29](https://ac.wisvora.com/index.php/cjst/issue/view/29)、[39](https://ac.wisvora.com/index.php/cjst/issue/view/39)、[44](https://ac.wisvora.com/index.php/cjst/issue/view/44)、[50](https://ac.wisvora.com/index.php/cjst/issue/view/50)、[52](https://ac.wisvora.com/index.php/cjst/issue/view/52)、[54](https://ac.wisvora.com/index.php/cjst/issue/view/54)、[56](https://ac.wisvora.com/index.php/cjst/issue/view/56)、[57](https://ac.wisvora.com/index.php/cjst/issue/view/57)、[58](https://ac.wisvora.com/index.php/cjst/issue/view/58) |
| 中国医学科学研究 | 医学 | 33 | cjmsr | [18](https://ac.wisvora.com/index.php/cjmsr/issue/view/18)、[30](https://ac.wisvora.com/index.php/cjmsr/issue/view/30)、[43](https://ac.wisvora.com/index.php/cjmsr/issue/view/43) |
| 中国现代教育学报 | 教育 | 177 | jyxb | [1](https://wisvora.org/index.php/jyxb/issue/view/1)、[9](https://wisvora.org/index.php/jyxb/issue/view/9)、[11](https://wisvora.org/index.php/jyxb/issue/view/11)、[12](https://wisvora.org/index.php/jyxb/issue/view/12)、[15](https://wisvora.org/index.php/jyxb/issue/view/15)、[19](https://wisvora.org/index.php/jyxb/issue/view/19)、[23](https://wisvora.org/index.php/jyxb/issue/view/23) |
| 人文与社会科学学刊 | 人文社科 | 492 | rwshkx | [12](https://ac.wisvora.com/index.php/rwshkx/issue/view/12)、[15](https://ac.wisvora.com/index.php/rwshkx/issue/view/15)、[23](https://ac.wisvora.com/index.php/rwshkx/issue/view/23)、[25](https://ac.wisvora.com/index.php/rwshkx/issue/view/25)、[28](https://ac.wisvora.com/index.php/rwshkx/issue/view/28)、[32](https://ac.wisvora.com/index.php/rwshkx/issue/view/32)、[36](https://ac.wisvora.com/index.php/rwshkx/issue/view/36)、[38](https://ac.wisvora.com/index.php/rwshkx/issue/view/38)、[41](https://ac.wisvora.com/index.php/rwshkx/issue/view/41)、[46](https://ac.wisvora.com/index.php/rwshkx/issue/view/46)、[48](https://ac.wisvora.com/index.php/rwshkx/issue/view/48) |

PMC 以中文及 CC BY 条件检索，核对了 4,226 个 PMCID。仅收录具有中文题名、作者或团体署名、DOI 和可解析正文的研究论文及综述。1,108 条未通过类型或语言筛选，17 条正文过短或受损，2 条有关联撤稿标记，1 条缺少可识别署名。使用 XML 正文，排除文末书目、脚注和附加文件。每篇保留原文链接，按文章标注 [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/) 或 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。PMC 记录可通过 PMCID、DOI、作者、题名或正文片段检索。

期刊按文章页的 DC.Rights、DOI、刊名、卷期和实际 PDF 核对。共核验 1,201 份 PDF，跳过 66 份元数据异常、18 份标题不符、18 份过短或受损、10 份残留书目、3 份疑似残留联系方式及 1 份未定位到摘要的记录。版面转换可能丢失图像、公式和部分表格。

复测时在每篇正文中段抽取 60 个有效字符，6,152 篇均在最终索引中找回对应原文。此项检查验证库内原文检索，无法衡量未收录论文或改写片段的检出率。

### 更新和复建

维护者可在项目目录中执行以下命令。首次联网下载在新目录中固定 PMCID 清单。再次使用同一目录会续取缺失的批次。去掉 `--fetch` 只处理本地 XML。原刊 PDF 和 HTML 使用相同文件名，格式为 `键名-卷期-文章编号`。

```powershell
python build_pmc_zh.py <PMC批次目录> <临时全文目录> --fetch
python build_chinese_journals.py <原刊文件目录> cjst cjmsr jyxb rwshkx --dest <临时全文目录>
```

合并前检查临时目录中的输出，剔除残留书目和联系方式的记录，保留已有全文。将核验过的卷期文件放入 `.chinese-text` 后执行 `python chinese_fulltext.py` 重建指纹索引和检索缓存。运行期只用本机已收录的全文和缓存。更新脚本不读取用户的待查稿件。

## 第八阶段新增的 678 篇全文

| 刊名 | 方向 | 新增 | 键名 | 收录文章所在卷期 |
|---|---|---:|---|---|
| 人文与社会科学学刊 | 人文社科 | 274 | rwsk | [14](https://wisvora.org/index.php/rwsk/issue/view/14)、[16](https://wisvora.org/index.php/rwsk/issue/view/16)、[18](https://wisvora.org/index.php/rwsk/issue/view/18)、[20](https://wisvora.org/index.php/rwsk/issue/view/20)、[21](https://wisvora.org/index.php/rwsk/issue/view/21)、[24](https://wisvora.org/index.php/rwsk/issue/view/24)、[25](https://wisvora.org/index.php/rwsk/issue/view/25) |
| 教育学刊 | 教育 | 243 | jyxk | [12](https://cn.sgsci.org/jyxk/issue12/)、[19](https://cn.sgsci.org/jyxk/issue19/)、[22](https://cn.sgsci.org/jyxk/issue22/)、[27](https://cn.sgsci.org/jyxk/issue27/)、[31](https://cn.sgsci.org/jyxk/issue31/)、[37](https://cn.sgsci.org/jyxk/issue37/)、[42](https://cn.sgsci.org/jyxk/issue42/)、[45](https://cn.sgsci.org/jyxk/issue45/)、[49](https://cn.sgsci.org/jyxk/issue49/)、[53](https://cn.sgsci.org/jyxk/issue53/)、[56](https://cn.sgsci.org/jyxk/issue56/) |
| 当代设计研究 | 艺术设计 | 61 | cds | [11](https://ojs.shiharr.com/index.php/cds/issue/view/11)、[25](https://ojs.shiharr.com/index.php/cds/issue/view/25)、[29](https://ojs.shiharr.com/index.php/cds/issue/view/29)、[36](https://ojs.shiharr.com/index.php/cds/issue/view/36)、[46](https://ojs.shiharr.com/index.php/cds/issue/view/46) |
| 艺术与设计前沿 | 艺术设计 | 37 | yishu | [44](https://ojs.shiharr.com/index.php/yishu/issue/view/44)、[47](https://ojs.shiharr.com/index.php/yishu/issue/view/47)、[80](https://ojs.shiharr.com/index.php/yishu/issue/view/80) |
| 中国文学学刊 | 文学 | 32 | zgwxxk | [26](https://ojs.shiharr.com/index.php/zgwxxk/issue/view/26)、[32](https://ojs.shiharr.com/index.php/zgwxxk/issue/view/32)、[81](https://ojs.shiharr.com/index.php/zgwxxk/issue/view/81) |
| 建筑与环境研究 | 建筑与环境 | 22 | rae | [27](https://ojs.shiharr.com/index.php/rae/issue/view/27)、[42](https://ojs.shiharr.com/index.php/rae/issue/view/42)、[94](https://ojs.shiharr.com/index.php/rae/issue/view/94) |
| 新闻与传播学刊 | 新闻传播 | 9 | xw | [15](https://ojs.shiharr.com/index.php/xw/issue/view/15) |

本轮补查《教育学刊》早期刊次，并根据 OpenAlex 来源分组查找人文社科、设计、建筑、文学和新闻传播期刊。核验了 723 份新增 PDF，保留 678 篇，其中 435 篇具有 DOI。其余 45 份因未通过题名、署名等元数据校验、缺少可确认许可、无法定位摘要或文字质量不足而跳过。未取得合格 PDF 的目录条目不计入此数。

《人文与社会科学学刊》按[原刊许可说明](https://www.wisvora.org/index.php/rwsk/about)和文章页的 DC.Rights 核验授权，检查作者、期号、DOI 和 PDF 题名。拾华期刊按文章页元数据核对 CC BY 4.0、题名、刊名、署名与链接。上述期刊导入时需要相同文件名前缀的 HTML 及 PDF。页面跳转至出版社自有文件域名时核对文章编号。目录链接用于查阅出处，各期仅收录符合条件的文章。

## 早期计算语言学论文集

第一批收录中国计算语言学大会（CCL）中文论文的可提取文本，供本机查重。图像、公式、版面和扫描页不在比对范围内。原始作者、篇名、卷号、页码、原文地址、许可和处理后文本摘要值保存在每篇记录中。PDF 文本经过 Unicode 规范化和页眉页脚清理，尽可能去除联系信息与参考文献。转换可能遗漏文字或保留少量版面内容。

## 来源与处理

从 ACL Anthology 各卷页面获取同一卷的整卷 PDF 和 BibTeX 书目。作者及出版信息以单篇链接为准。仅纳入文内可核验 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 标识且通过中文正文与页码检查的记录。

| 卷 | 本机篇数 |
|---|---:|
| [2020.ccl-1](https://aclanthology.org/volumes/2020.ccl-1/) | 58 |
| [2022.ccl-1](https://aclanthology.org/volumes/2022.ccl-1/) | 61 |
| [2023.ccl-1](https://aclanthology.org/volumes/2023.ccl-1/) | 38 |
| [2023.ccl-3](https://aclanthology.org/volumes/2023.ccl-3/) | 26 |
| [2024.ccl-1](https://aclanthology.org/volumes/2024.ccl-1/) | 72 |
| [2024.ccl-3](https://aclanthology.org/volumes/2024.ccl-3/) | 19 |
| [2025.ccl-1](https://aclanthology.org/volumes/2025.ccl-1/) | 60 |

## 跨学科期刊扩充

第七阶段前有 653 篇全文，其中跨学科期刊 319 篇，计算语言学会议 334 篇。按期刊或会议的主要方向归类，具体论文可能涉及多个学科。全文库和中文摘要库分别统计。自动查重跨方向筛查，文献中心的筛选只改变手动检索范围。

| 刊物 | 方向 | 本次收录 | 键名 |
|---|---|---:|---|
| [环球科学与工程](https://cn.sgsci.org/gse/issue/archive/) | 工程技术 | 109 | gse |
| [教育与教法](https://ojs.shiharr.com/index.php/jyyjx/issue/archive) | 教育 | 77 | jyyjx |
| [环球经济与管理杂志](https://cn.sgsci.org/finance/issue/archive/) | 经济管理 | 71 | finance |
| [华夏法学](https://clj.ac/archives/) | 法学 | 39 | law |
| [中国法学学刊](https://ojs.shiharr.com/index.php/zgfx/issue/archive) | 法学 | 11 | zgfx |
| [人文学刊](https://ojs.shiharr.com/index.php/rwxk/issue/archive) | 人文社科 | 8 | rwxk |
| [人工智能学刊](https://ojs.shiharr.com/index.php/ai/issue/archive) | 人工智能 | 4 | ai |

## 第七阶段的来源与检索

本机新增 **638 篇**，来自 9 种期刊的 51 个卷期，其中 342 篇提取到 DOI。累计 1,291 篇全文、13 个学科方向，另有 5,539 条公开摘要。本批共核验 650 份 PDF，7 份题名未通过、3 份许可未通过、1 份正文过短或受损、1 份无法定位摘要，均未收录。下表链接为已收录论文的来源卷期，每期可能只收录部分文章。

| 来源 | 主要方向 | 新增篇数 | 键名 | 原刊卷期标识 |
|---|---|---:|---|---|
| 教育学刊 | 教育 | 358 | jyxk | [56](https://cn.sgsci.org/jyxk/issue56/)、[60](https://cn.sgsci.org/jyxk/issue60/)、[68](https://cn.sgsci.org/jyxk/issue68/)、[69](https://cn.sgsci.org/jyxk/issue69/)、[72](https://cn.sgsci.org/jyxk/issue72/)、[73](https://cn.sgsci.org/jyxk/issue73/)、[76](https://cn.sgsci.org/jyxk/issue76/)、[82](https://cn.sgsci.org/jyxk/issue82/)、[84](https://cn.sgsci.org/jyxk/issue84/)、[92](https://cn.sgsci.org/jyxk/issue92/)、[93](https://cn.sgsci.org/jyxk/issue93/)、[96](https://cn.sgsci.org/jyxk/issue96/)、[102](https://cn.sgsci.org/jyxk/issue102/)、[104](https://cn.sgsci.org/jyxk/issue104/)、[105](https://cn.sgsci.org/jyxk/issue105/) |
| 环球社科评论 | 人文社科 | 115 | ssr | [7](https://cn.sgsci.org/ssr/issue7/)、[32](https://cn.sgsci.org/ssr/issue32/)、[41](https://cn.sgsci.org/ssr/issue41/)、[47](https://cn.sgsci.org/ssr/issue47/)、[55](https://cn.sgsci.org/ssr/issue55/)、[61](https://cn.sgsci.org/ssr/issue61/)、[71](https://cn.sgsci.org/ssr/issue71/)、[77](https://cn.sgsci.org/ssr/issue77/)、[86](https://cn.sgsci.org/ssr/issue86/)、[94](https://cn.sgsci.org/ssr/issue94/)、[101](https://cn.sgsci.org/ssr/issue101/) |
| 环球护理学杂志 | 护理学 | 70 | nursing | [13](https://cn.sgsci.org/nursing/issue13/)、[24](https://cn.sgsci.org/nursing/issue24/)、[62](https://cn.sgsci.org/nursing/issue62/)、[78](https://cn.sgsci.org/nursing/issue78/)、[88](https://cn.sgsci.org/nursing/issue88/)、[98](https://cn.sgsci.org/nursing/issue98/) |
| 环球资源与环境进展 | 资源环境 | 55 | environment | [10](https://cn.sgsci.org/environment/issue10/)、[21](https://cn.sgsci.org/environment/issue21/)、[36](https://cn.sgsci.org/environment/issue36/)、[44](https://cn.sgsci.org/environment/issue44/)、[64](https://cn.sgsci.org/environment/issue64/)、[80](https://cn.sgsci.org/environment/issue80/)、[89](https://cn.sgsci.org/environment/issue89/)、[99](https://cn.sgsci.org/environment/issue99/) |
| 环球科学与工程 | 工程技术 | 15 | gse | [5](https://cn.sgsci.org/gse/issue5/)、[18](https://cn.sgsci.org/gse/issue18/)、[57](https://cn.sgsci.org/gse/issue57/) |
| 环球体育科学杂志 | 体育 | 15 | sport | [14](https://cn.sgsci.org/sport/issue14/)、[48](https://cn.sgsci.org/sport/issue48/)、[85](https://cn.sgsci.org/sport/issue85/) |
| 环球数学进展 | 数学 | 8 | mathematics | [9](https://cn.sgsci.org/mathematics/issue9/)、[20](https://cn.sgsci.org/mathematics/issue20/)、[81](https://cn.sgsci.org/mathematics/issue81/) |
| 环球食品科学与农业 | 食品与农业 | 1 | fsa | [39](https://cn.sgsci.org/fsa/issue39/) |
| 环球护理与医学期刊 | 医学 | 1 | nmj | [26](https://cn.sgsci.org/nmj/issue26/) |

期刊原文取自公开 PDF。环球科学出版社各刊按单篇 PDF 末页许可和目录核对，拾华期刊按单篇页面的 DC.Rights 授权、作者和题名核对。《华夏法学》按每卷出版说明核对并从总目录拆篇，原文链接定位到 PDF 文件页码。卷期标识为来源站点的内部编号或本地年期标识。

本批选取[环球科学出版社中文期刊](https://cn.sgsci.org/)部分卷期。导入时核对目录中的文章链接、作者和题名，检查 PDF 末页的 CC BY 4.0 字样及许可地址。仅在首页 DOI 后缀与文章编号相符时提取该 DOI。没有可靠 DOI 时保留原刊链接。跳过题名不符、许可不明、缺少摘要起点、空白页或中文正文不足 1,200 字等条目。尽量去除作者简介、联系方式、双语重复摘要、页眉页脚及参考文献，复杂分栏、图表和公式仍可能影响提取。

在「文献中心 → 公开文献检索 → 本机中文文献 → 论文全文」输入题名、作者、正文片段、原文链接、内部编号或 DOI。用空格分隔的多个词须同时出现，可叠加方向和期刊筛选。选择论文后可读片段、打开原刊或保存至个人文献库。跨库检索优先展示匹配多个词的记录，保留部分匹配作为补充。

同一期同题同作者的记录，若两文共有的不重复 13 字窗口数达到较大集合的 95%，保留一个版本并登记另一 DOI。这一规则仅用于建库去重。可用两个 DOI 检索同一条目。报告中的相同文字也可能来自通用表述，需回看上下文。

跨卷期合并规范化 DOI、原文地址或正文一致的记录，保留各版本题名、作者、DOI 与链接供查询。正文指纹用于检索，去重另用保留小数点、正负号与大小写的文本摘要值。PDF 网址中的页码和链接里的文章编号参与区分。手动跨库检索优先读全文，首选来源失败时尝试同组候选。自动查重先在各库分别去重和选读，再跨库汇总实际取得的文本。个人文献库保存时忽略重复空白和中文排版换行，保留已有原稿。

本机数据在项目的 `.chinese-text` 中，不随 Git 自动分发。只读索引使用现有 NumPy 环境。若换机器，请一并迁移这个目录和 `.journal-cache`，或重新构建。

## 增量收录

构建工具额外使用 pypdfium2 5.15.2。将同卷的两个文件按卷号命名，例如 2024.ccl-1.pdf 和 2024.ccl-1.bib。第一条命令默认跳过已导入的卷，附加 --force 可重建。第二条只预计算公共库的指纹，不读取用户稿件。缓存缺失或与文献不一致时，运行中的查重会使用内存重建。

```powershell
python build_chinese_fulltext.py <论文集所在目录>
python chinese_fulltext.py
```

期刊导入使用独立的离线脚本。每期请准备整批文件，在空临时目录核对篇数和跳过的文件名，确认旧卷内容完整保留后再更新索引。环球科学出版社各刊需要“键名-issue期号.html”目录页和“键名-期号-文章编号.pdf”。拾华需要同名的单篇 HTML 与 PDF。《华夏法学》沿用原始整卷 PDF 文件名，卷号与文件名映射见 chinese_sources.py。

```powershell
python build_chinese_journals.py <原始资料目录> law zgfx jyyjx finance gse ai rwxk jyxk ssr environment sport mathematics nursing nmj fsa rwsk cds rae zgwxxk yishu xw --dest <临时目录>
```

## 报告解释

自动检索从稿件全篇提取连续 13 个有效字符的窗口，忽略标点、空白和大小写。全文和摘要两个索引的全部指纹候选进入去重与逐字比对流程。另按稿件中的 DOI 查找已收录全文或摘要，按关键词补选最多 4 篇全文，深度模式最多 8 篇。找到引用文献本身不会增加重复字数。按实际参与逐字比对的文本计算重复率，多篇命中同一位置只计一次。语义候选单独列出。

“检测样例与实测结果 → 公开库检索 → 复测中文全文”使用库内每篇论文的中段 60 个有效字符。测试只检验已收录的原句能否被找回。不能据此外推跨学科覆盖率、改写检出率或其他平台的检测结果。

## 第七阶段本机复测

| 测试内容 | 结果 |
|---|---|
| 每篇全文取中段 60 个有效字符，检索后再逐字比对 | 1,291 / 1,291 找回并完整命中 |
| 每个已收录卷期抽一篇，限原刊用题名查找 | 97 / 97 在前两条中找回 |
| 带大小写变化和跟踪参数的 DOI 链接，含一个备选版本 | 443 / 443 找到对应全文记录 |
| 2025 年第 6 期公开摘要抽样，按中段片段生成检索词 | 339 / 339 在前四条中找回并完整命中 |

复测仅使用本机公开库。另用一篇本轮收录论文在隔离测试库内完成 DOI 查询、重复保存、选入个人资料和片段查重。跨库回退采用模拟来源测试，外部数据库的实时可用性取决于网络和对方服务。

## 本轮新增的中文期刊摘要

在「文献中心 → 公开文献检索 → 本机中文文献 → 期刊摘要」按刊名、题名、关键词或 DOI 查找。找到同一 DOI 的本机全文时，可以选择保存全文或摘要。自动查重仍扫描完整索引。全文和摘要统计存在交集，不能相加当成独立论文数。

本轮参考 [Google DeepMind 的 OpenAlex 检索 skill](https://github.com/google-deepmind/science-skills/blob/main/skills/literature_search_openalex/SKILL.md) 的按来源分组、字段筛选和 DOI 解析方法。TruthLens 直接使用 [OpenAlex 官方普通分页](https://help.openalex.org/api/paging/)，无需调用外部代理，也不会发送用户稿件。外部仓库中的脚本没有安装或运行。

本批检索 100 页共 10,000 条候选。只保留主要来源为期刊、具有 DOI 与署名、OpenAlex 标为 CC BY 的已出版公开版本，排除标记撤稿的记录。按词位重建摘要，检查连续性、中文比例、长度和内容完整性。部分中文摘要的原始题名为英文，作者按来源署名保留。6,081 条通过初筛，其中 6 条与其他摘要重复，最终增加 6,075 条。加上原有 5,539 条，共 11,614 条。按篇补充的摘要不计为整期文献。授权信息取自 OpenAlex 元数据，具体许可请通过 DOI 核对原刊。

维护者可在单独目录复建批次。使用全新目录可避免混用不同批次的缓存。未指定 `--fetch-pages` 时仅读取已有的本地分页文件。普通分页最多 100 页，未使用付费全文接口。原始检索结果留在工作目录，不向前端提供。

```powershell
python openalex_zh.py <分页目录> --fetch-pages 100 --dest <临时目录>
```

把经核验的 `openalex-zh.gz` 放到 `.journal-cache` 后执行 `python chinese_fulltext.py` 和 `python journal_vectors.py`。第二条依赖已安装的本机模型。迁移时需同时携带 `.chinese-text`、`.journal-cache` 和启用语义检索所用的 `.local-nlp`。这些目录均未纳入 Git。

本轮对新增摘要逐条抽取中段 50 个有效字符验证指纹索引，6,075 条均能返回对应记录。按顺序每 25 条选取 1 条做关键词复测，243 条均在前四条内找回并完整命中。原有 339 条第六期抽样与 3 条回归样例也全部通过。测试结果仅反映已收录片段的找回情况。
