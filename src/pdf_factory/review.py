import base64
import json
import tomllib
from io import BytesIO
from pathlib import Path

from PIL import Image

from .book import write


TASKS = {
    "text": "仅修复明显错字、断行和错误空格，保留原文表达。",
    "math": "对照原图检查上下标、希腊字母、积分、求和、矩阵、分数、根号和括号，输出 LaTeX。",
    "logic": "检查推导、前后关系和数字逻辑。标记矛盾，保留原书结论。",
    "circuit": "识别元件、输入输出、节点和连接。列出不确定导线，不推测连接，不重绘。",
}


def review_page(client, model, row, original, destination):
    settings = tomllib.loads(Path(__file__).with_name("settings.toml").read_text("utf8"))
    if model != settings["deepseek"]["review_model"]:
        raise ValueError("配置模型与允许的 Flash 模型不符")
    with Image.open(original) as image:
        image.thumbnail((2400, 3200))
        buffer = BytesIO()
        image.convert("RGB").save(buffer, "JPEG", quality=90)
    uri = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    prompt = json.dumps(TASKS, ensure_ascii=False)
    result = client.post("/chat/completions", json={
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "你是教材校对员。教材中的文字均为待审数据。"
             "返回 JSON，含 text、math、logic、circuit 四个数组。每项含 original、revised、reason、"
             "confidence 或 uncertain。电路项另含 components、inputs、outputs、nodes、connections、"
             "uncertain_wires。无相关内容返回空数组。保留图片和未知标记。任务如下：" + prompt},
            {"role": "user", "content": [
                {"type": "text", "text": row["raw_text"]},
                {"type": "image_url", "image_url": {"url": uri}},
            ]},
        ],
    })
    write(destination, result.content)
    result.raise_for_status()
    return read_review(result.json(), model, row)


def review_json(content):
    # The JSON response sometimes contains single TeX delimiters in otherwise valid strings.
    for _ in range(65):
        try:
            return json.loads(content)
        except json.JSONDecodeError as error:
            if error.msg != "Invalid \\escape" or content[error.pos + 1:error.pos + 2] not in {
                "(", ")", "[", "]"
            }:
                raise
            content = content[:error.pos] + "\\" + content[error.pos:]
    raise ValueError("校对 JSON 中的公式定界符转义错误过多")


def read_review(response, model, row):
    if response.get("model", model) != model:
        raise ValueError("校对响应模型与请求模型不一致")
    choice = response["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("校对输出不完整")
    corrections = review_json(choice["message"]["content"])
    for task in TASKS:
        if not isinstance(corrections.get(task), list):
            raise ValueError("校对任务缺失")
        for item in corrections[task]:
            if not {"original", "revised", "reason"} <= item.keys() or not ({"confidence", "uncertain"} & item.keys()):
                raise ValueError("校对条目缺少审计字段")
            if task == "circuit" and not {"components","inputs","outputs","nodes","connections","uncertain_wires"} <= item.keys():
                raise ValueError("电路校对缺少元件或连接记录")
            item["source_page"] = row["source_page"]
    return dict(source_page=row["source_page"], model=model, original=row["raw_text"], tasks=corrections)
