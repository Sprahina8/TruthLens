"""Two opt-in smoke tests. Only fixed, synthetic evidence goes to the model."""
from io import BytesIO
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont

from compare import compare_images
from compare_inputs import CarriedFile, read_material
from review import review_document


SAMPLE = ("教学研究项目\n研究方法\n本次测验共有120人参加，78人通过。\n"
          "研究结论\n本次测验的通过率为75%。")


def key_notice(value):
    """Check common copy/paste errors without printing any part of the key."""
    if not value:
        return "请在左侧「连接设置」填写 OpenAI API Key，按回车后即可联测。"
    if value.lower().startswith(("bearer ", "authorization:", "openai_api_key=")):
        return "密钥栏只填写密钥本身，请去掉请求头或变量名。"
    if value.startswith(("proj_", "org-", "org_", "key_", "sk-admin-", "https://")):
        return "这里需要项目的 API 密钥。项目 ID、组织 ID、管理密钥或网页地址不能用于这次联测。"
    if any(c in value for c in ("*", "•", "…", "...")):
        return "输入中含有遮罩或省略号，请使用完整的原始密钥。"
    if value.startswith(("'", '"')) or value.endswith(("'", '"')):
        return "请去掉密钥两端的引号。"
    if not value.isascii() or any(ch.isspace() for ch in value):
        return "密钥中含有空白或非英文字符，请检查粘贴内容。"
    return ""


def failure_notice(exc):
    # Never echo raw provider messages. They can contain credential fragments.
    status = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    if status == 401:
        # SDK versions differ in whether they unwrap the nested error object.
        body = getattr(exc, "body", None)
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            body = body["error"]
        details = body if isinstance(body, dict) else {}
        code = code or details.get("code")
        message = str(details.get("message") or getattr(exc, "message", "")).casefold()
        if code == "invalid_api_key" or "incorrect api key" in message or "invalid api key" in message:
            return "授权失败（401），服务端未认可此密钥。请核对密钥签发平台和所属项目。"
        if "missing scopes" in message or "insufficient permissions" in message:
            return "授权失败（401），当前密钥或账号缺少本次请求需要的权限。请核对项目角色和密钥权限。"
        if "ip allowlist" in message or "ip not authorized" in message or "ip is not authorized" in message:
            return "授权失败（401），当前网络不在项目或组织允许的 IP 范围内。"
        if "member of an organization" in message:
            return "授权失败（401），当前账号需要加入有 API 访问权限的组织。"
        if "project" in message and ("mismatch" in message or "does not match" in message):
            return "授权失败（401），项目与密钥不匹配，请核对密钥所属项目。"
        if "organization" in message and ("mismatch" in message or "does not match" in message):
            return "授权失败（401），组织与密钥不匹配，请核对密钥所属组织。"
        if "didn't provide an api key" in message or "missing authentication" in message or "missing bearer" in message:
            return "授权失败（401），服务端没有收到认证信息。请检查请求链路是否保留了授权头。"
        if "deactivated" in message or "revoked" in message:
            return "授权失败（401），服务端提示账号或凭据已停用，请核对项目状态。"
        return "授权失败（401），请核对密钥、组织与项目的访问限制。"
    if status == 403:
        return "访问被拒绝（403），请检查服务可用性及项目权限。"
    if status == 404:
        return "接口或模型不可用（404），请核对服务地址及模型权限。"
    if status == 429:
        if code in ("insufficient_quota", "credit_balance_exhausted", "project_spend_limit_exceeded",
                    "organization_spend_limit_exceeded", "api_key_spend_limit_exceeded"):
            return "请求受限（429），请核对项目余额和使用上限。"
        return "请求受限（429），请稍后重试或核对额度。"
    return "请求未完成，请检查网络或模型返回。"


def check_connection(client):
    """Request only model metadata. No manuscript, images or generation."""
    try:
        model = client.models.retrieve("gpt-4.1-mini")
    except Exception as exc:
        return failure_notice(exc)
    if model.id == "gpt-4.1-mini":
        return "已读取 gpt-4.1-mini 的模型信息。实际审查与识图仍需单独联测。"
    return "模型信息不匹配，请核对连接配置。"


def notices():
    font = next((Path(p) for p in ("C:/Windows/Fonts/msyh.ttc",
            "/System/Library/Fonts/PingFang.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc") if Path(p).is_file()), None)
    if font is None:
        return ()
    face = ImageFont.truetype(str(font), 48)
    images = []
    for day in (21,23):
        paper = Image.new("RGB", (1520,640), "white")
        pen = ImageDraw.Draw(paper)
        for i,line in enumerate(("教学研究项目报名通知","活动编号：DEMO-01",
                f"报名截止：12月{day}日","招募名额：80人",
                "共有120人参加测试，其中78人通过，通过率为75%。",
                "在相同条件下重复测量可以观察实验结果的稳定程度。")):
            pen.text((58,35+i*94),line,font=face,fill="#131d32")
        buf = BytesIO()
        paper.save(buf,"PNG")
        images.append(buf.getvalue())
    return tuple(images)


def _check_text(client):
    doc = review_document(client, SAMPLE)
    for issue in doc.report.issues:
        quotes = [issue.quote, *issue.related_quotes]
        if not all(q.strip() and q in SAMPLE for q in quotes):
            continue
        evidence = "".join(quotes)
        reason = re.sub(r"\s+", "", issue.explanation + issue.suggestion)
        if (doc.complete and all(x in evidence for x in ("120","78","75%"))
                and re.search(r"(?<![\d.])65(?:\.0+)?[%％]",reason)):
            return "通过，原文引证齐全并检出应为 65%"
    return "需复核，未同时找到两处原文证据和 65% 的复算结果"


def _check_images(client, pictures):
    pair = [read_material("", [CarriedFile(k+".png", data)]) for k,data in zip("AB",pictures)]
    diffs, _, readings = compare_images(client,*pair)
    for diff in diffs:
        if (diff.source_a,diff.source_b) != ("A图1","B图1"):
            continue
        if all(not readings[src].unreadable and f"12月{day}日" in re.sub(r"\s+","",quote)
               for src,day,quote in (("A图1",21,diff.quote_a),("B图1",23,diff.quote_b))):
            return "通过，两张图片分别引证 12 月 21 日和 23 日"
    return "需复核，未获得同时对应两张图的日期证据"


def run_checks(client, pictures):
    results = {}
    for label, check in (("稿件审查",lambda: _check_text(client)),
                         ("图文对照",lambda: _check_images(client,pictures))):
        if label == "图文对照" and len(pictures)!=2:
            results[label] = "未运行，缺少生成样图的中文字体"
            continue
        try:
            results[label] = check()
        except Exception as exc:
            results[label] = failure_notice(exc)
            if getattr(exc,"status_code",None) in (401,403,404,429):
                if label == "稿件审查":
                    results["图文对照"] = "未运行，第一项请求未获通过，未发送图片。"
                break
    return results
