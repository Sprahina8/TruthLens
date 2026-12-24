"""One short PLOS ONE abstract excerpt per DOI, with manually constructed variants.

Original excerpts via Crossref. Source links and attribution accompany each record.
The Chinese translations, paraphrases and independent controls are test inputs,
not findings attributed to the authors.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    topic: str
    doi: str
    authors: str
    original: str
    paraphrase: str
    translation: str
    control: str

    @property
    def link(self):
        return "https://doi.org/" + self.doi


SAMPLES = (
    Sample("学术写作", "10.1371/journal.pone.0304807",
           "Chemaya & Martin (2024)",
           "The rapid advances in Generative AI tools have produced both excitement and worry about how AI will impact academic writing.",
           "Rapid progress in generative AI tools has sparked both enthusiasm and concern about their effects on academic writing.",
           "生成式人工智能工具发展迅速，人们对它将如何影响学术写作既兴奋又担忧。",
           "The writing seminar required all participants to bring a printed draft for discussion."),
    Sample("考试与评估", "10.1371/journal.pone.0305354",
           "Scarfe et al. (2024)",
           "In universities and schools, many forms of assessment, such as coursework, are completed without invigilation.",
           "Students in schools and universities complete many assessments, including coursework, without a proctor.",
           "在大学和中小学，课程作业等许多考核都是在无人监考的情况下完成的。",
           "The exam timetable lists the building and room assigned to each class."),
    Sample("平台竞争", "10.1371/journal.pone.0272416",
           "Collis & Eggers (2022)",
           "Our results also suggest that antitrust authorities should consider instant messaging and social media services as direct competitors before approving acquisitions.",
           "The findings suggest that before clearing a takeover, competition regulators should treat messaging apps and social networks as direct rivals.",
           "研究结果还表明，反垄断机构在批准收购之前应把即时通信与社交媒体服务视为直接竞争者。",
           "The app allows each user to select a different notification sound for every chat."),
    Sample("城市林业", "10.1371/journal.pone.0326562",
           "Velasquez-Camacho et al. (2025)",
           "For this study, our focus is on large trees, defined as those with a canopy diameter exceeding seven meters.",
           "The research focuses on large trees whose crowns measure more than seven metres across.",
           "本研究聚焦大型树木，指的是树冠直径超过七米的树木。",
           "The park publishes a seasonal guide to the flowering times of its native shrubs."),
    Sample("城市遥感", "10.1371/journal.pone.0341615",
           "Yan et al. (2026)",
           "As a representative city in China’s arid western region, the analysis utilizes multi-source remote sensing data and socioeconomic statistics from 2010 to 2024.",
           "The analysis of a typical city in western China's dry region combines socioeconomic statistics with remote sensing data from multiple sources for 2010–2024.",
           "研究以中国西部干旱地区的代表性城市为例，采用了2010年至2024年的多源遥感数据和社会经济统计资料。",
           "The municipal archive stores its oldest street maps in a temperature-controlled room."),
    Sample("摘要质量", "10.1371/journal.pone.0297701",
           "Hwang et al. (2024)",
           "The overall quality score (OQS) of each abstract was determined by the total number of adequately reported components from the 18-item CONSORT-A checklist.",
           "To score an abstract's overall quality, reviewers counted how many of the 18 CONSORT-A items were reported adequately.",
           "每篇摘要的总体质量评分取决于它充分报告了十八项 CONSORT-A 清单中的多少项内容。",
           "The journal asks authors to submit a separate file containing their contact details."),
)


# Independently constructed Chinese rewrites, topical controls and contradictions.
CHINESE_VARIANTS = [['持续一学期的每周反馈帮助学生在写作任务中更早发现论证漏洞。', '学生每周都收到点评，坚持一个学期后，他们在写作时能更快察觉推理上的缺陷。', '学生每周收到一次教室安排通知，一个学期结束后统一归还教材。'],
    ['企业研发投入的增长并未显著提高新产品的市场占有率。', '尽管研发经费增加，但企业新品的市场份额并没有明显上升。', '企业新产品的市场占有率按季度公开，研发人员可以查阅原始记录。'],
    ['城市公园中较高的树冠覆盖率有助于降低夏季午后的地表温度。', '夏天下午，城市公园里树木遮蔽面积越大，地面就越凉爽。', '城市公园夏季午后开展树冠覆盖率测绘培训，报名者需要自行携带设备。'],
    ['在同等降雨条件下，透水铺装可以减少路面的积水。', '降水量相同时，使用可渗水的铺路材料能让道路上留下的水更少。', '研究人员对路面铺装的施工成本和雨季维护费用进行了比较。'],
    ['采用分层抽样能够改善不同年龄段在问卷样本中的代表性。', '把人群按年龄分组后分别抽取受访者，可使调查样本更好地反映各年龄群体。', '问卷调查完成后，不同年龄段的参与者收到了同样的答谢礼物。'],
    ['远程办公减少了通勤时间，但也模糊了工作和家庭生活的边界。', '在家上班虽然节省了上下班路上的时间，却让人更难把职业与家庭生活分开。', '这份通勤调查仅向远程办公的员工开放，问卷填写时间约为三分钟。']]

CONTRASTS = [['After the change, the proportion of students completing the course increased from 62% to 81%.', 'After the change, the proportion of students completing the course increased from 62% to 71%.'],
    ['每周进行额外训练显著提高了受试者的阅读速度。', '每周进行额外训练并未显著提高受试者的阅读速度。'],
    ['The price of electricity decreased during the evening peak period.', '晚间用电高峰期的电价有所上升。'],
    ['实验组的睡眠时长明显增加，对照组的睡眠时长基本不变。', '对照组的睡眠时长明显增加，实验组的睡眠时长基本不变。'],
    ['An increase in bus frequency reduced the average waiting time at stops.', 'Increasing bus frequency did not reduce the average waiting time at stops.'],
    ['课程结束后，参加调查的学生中有三成选择了继续学习。', '课程结束后，参加调查的学生中有七成选择了继续学习。']]
