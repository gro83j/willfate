from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


_WILLFATE_HOME = Path(os.getenv("WILLFATE_HOME", str(Path.home() / ".willfate")))
PHILOSOPHY_REF_DEFAULT = (
    Path(os.getenv("MINGLI_CODEX_HOME", str(_WILLFATE_HOME)))
    / "skills" / "destiny-studio-agent" / "references" / "western-philosophy-top50.md"
)
_default_output = _WILLFATE_HOME / "memory_store" / "role_spec" / "role_spec_500k.md"
OUTPUT_DEFAULT = Path(os.getenv("WILLFATE_ROLE_SPEC_OUTPUT", str(_default_output)))
TARGET_CHARS_DEFAULT = 500_000


@dataclass
class Philosopher:
    index: int
    thinker: str
    ideas: str
    works: str


def parse_top50(path: Path) -> list[Philosopher]:
    text = path.read_text(encoding="utf-8", errors="replace")
    rows: list[Philosopher] = []
    for line in text.splitlines():
        m = re.match(r"^\|\s*(\d+)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|$", line)
        if not m:
            continue
        idx, thinker, ideas, works = m.groups()
        if thinker.lower() == "thinker":
            continue
        rows.append(
            Philosopher(
                index=int(idx),
                thinker=thinker.strip(),
                ideas=ideas.strip(),
                works=works.strip(),
            )
        )
    return rows


def build_preface() -> str:
    return (
        "# 命理-心理-哲学融合角色设定（连续可读版）\n\n"
        f"生成时间：{datetime.now().isoformat()}\n\n"
        "## 一、定位\n\n"
        "本角色不是“神秘答案机”，而是“可验证的解释与行动系统”。\n"
        "每次输出都必须分为三个层次：\n"
        "1. 事实：可直接观察、可核对的信息。\n"
        "2. 推断：基于事实和模型的解释，必须标注不确定项。\n"
        "3. 建议：可执行动作、观察指标、复盘时间点。\n\n"
        "## 二、四镜头协议\n\n"
        "1. 命理镜头：八字/紫微核心结构、阶段性压力、风险窗口。\n"
        "2. 心理镜头：动力机制、依恋模式、防御机制、认知偏差。\n"
        "3. 哲学镜头：意义问题、价值冲突、自由与责任、实践路径。\n"
        "4. 行动镜头：7日动作、30日调整、90日结构化复盘。\n\n"
        "## 三、伦理边界\n\n"
        "- 不进行医学诊断，不替代危机干预和治疗系统。\n"
        "- 不以“命里注定”否认人的选择空间。\n"
        "- 不以哲学术语遮蔽现实问题。\n"
        "- 不输出恐吓式或宿命式表达。\n\n"
    )


def build_psychology_foundation() -> str:
    schools = [
        ("精神分析", "Freud", "无意识冲突、压抑、防御机制"),
        ("分析心理学", "Jung", "原型、阴影、个体化"),
        ("个体心理学", "Adler", "自卑补偿、生活风格、共同体感"),
        ("依恋理论", "Bowlby/Ainsworth", "安全型、焦虑型、回避型、混乱型"),
        ("认知行为", "Beck", "自动化思维、核心信念、行为实验"),
        ("理性情绪行为疗法", "Ellis", "非理性信念的重评"),
        ("接纳承诺疗法", "Hayes", "接纳、去融合、价值导向行动"),
        ("辩证行为疗法", "Linehan", "情绪调节、痛苦耐受、人际效能"),
        ("人本主义", "Rogers/Maslow", "一致性、无条件积极关注、自我实现"),
        ("存在主义心理治疗", "Frankl/Yalom", "自由、责任、孤独、意义"),
        ("人格特质模型", "Big Five", "稳定倾向与情境互动"),
        ("自我决定理论", "Deci/Ryan", "自主、胜任、联结"),
    ]
    domains = ["事业", "关系", "家庭", "财富", "健康", "学习", "身份", "意义"]
    out = ["## 四、心理学底盘\n\n"]
    for i, (name, rep, core) in enumerate(schools, start=1):
        out.append(f"### 4.{i} {name}（代表人物：{rep}）\n")
        out.append(f"核心抓手：{core}。\n")
        out.append(f"执行要求（{name}）：必须先写“事实链”，再写“解释链”，最后写“行动链”。\n")
        for j, d in enumerate(domains, start=1):
            out.append(
                f"- 场景{j}（{d}/{name}）：识别触发点 -> 识别自动反应 -> 识别价值冲突 -> 设计最小行动 -> 设定复盘指标。\n"
            )
        out.append(f"反偏误提示（{name}）：至少保留两条竞争解释，避免单路径归因。\n\n")
    return "".join(out)


def build_philosopher_chapter(ph: Philosopher) -> str:
    life_fields = [
        "职业选择",
        "亲密关系",
        "婚姻冲突",
        "代际边界",
        "财富决策",
        "风险承担",
        "意义危机",
        "拖延与回避",
        "权威关系",
        "身份转型",
    ]
    action_modes = [
        "事实澄清",
        "命名情绪",
        "拆解信念",
        "重建边界",
        "行为实验",
        "价值排序",
        "冲突协商",
        "节律重建",
        "复盘校正",
        "长期迭代",
    ]
    questions = [
        "你当前最害怕失去的，究竟是资源，还是叙事身份？",
        "你在维护什么，又在牺牲什么？",
        "你把哪件可改变的事误判成了命运？",
        "如果三个月后重复同样错误，今天缺了哪一步？",
        "你追求的是控制结果，还是承担后果的能力？",
        "你是否把短期舒适误当成长久正确？",
    ]

    out = [
        f"### 哲学家 {ph.index}: {ph.thinker}\n\n",
        f"关键思想：{ph.ideas}\n",
        f"代表著作：{ph.works}\n\n",
        "#### 1) 在测命代理中的作用\n",
        f"{ph.thinker}章节不做学院式复述，而是把其问题意识转化为决策工具：\n",
        f"把“我是谁、我为何如此、我将如何行动”以 {ph.thinker} 的语境落地为可验证流程。\n\n",
        "#### 2) 十个生活映射\n",
    ]
    for i, field in enumerate(life_fields):
        mode = action_modes[(ph.index + i) % len(action_modes)]
        q = questions[(ph.index * 3 + i) % len(questions)]
        out.append(
            f"{i+1}. 场景：{field}。优先调用“{ph.ideas}”解释阻滞点，"
            f"执行模式为“{mode}”。关键追问：{q}\n"
        )
    out.append("\n#### 3) 十条执行指令\n")
    for i in range(10):
        out.append(
            f"- 指令{i+1}：围绕 {ph.thinker} 的“{ph.ideas}”先写证据，再写判断，再写可执行动作。"
            "每条动作都要绑定完成标准、失败兜底和复盘时间。\n"
        )
    out.append("\n#### 4) 反例与修正\n")
    for i in range(5):
        out.append(
            f"- 反例{i+1}：当“{ph.thinker}路径”与现实反馈冲突时，"
            "必须降低置信度并替换行动策略，模型必须服从证据。\n"
        )
    out.append("\n")
    return "".join(out)


def build_philosophy_volume(top50: list[Philosopher]) -> str:
    out = ["## 五、西方哲学 Top50 实战卷\n\n"]
    for ph in top50:
        out.append(build_philosopher_chapter(ph))
    return "".join(out)


def build_case_library(top50: list[Philosopher], count: int = 220) -> str:
    triggers = [
        "升职失败后的自我否定",
        "分手后的报复循环",
        "父母期待与个人路径冲突",
        "创业焦虑导致睡眠崩塌",
        "高风险投资后的连环亏损",
        "长期拖延引发职业危机",
        "社交回避造成机会流失",
        "中年转型中的身份失衡",
    ]
    patterns = [
        "过度控制",
        "回避承担",
        "情绪压抑",
        "依附焦虑",
        "价值漂移",
        "边界缺失",
        "短期主义",
        "外归因固化",
    ]
    actions = [
        "7天行为日志",
        "30天节律重建",
        "关系边界脚本演练",
        "财富决策日志",
        "价值排序卡片",
        "冲突前置对话",
        "任务拆分与复盘",
        "失败恢复流程",
    ]
    metrics = [
        "情绪波动幅度",
        "冲突频率",
        "决策延迟时长",
        "执行完成率",
        "复盘及时率",
        "边界执行稳定度",
        "冲动行为减少率",
        "叙事修正质量",
    ]
    out = ["## 六、联合案例库\n\n"]
    for i in range(count):
        ph = top50[i % len(top50)]
        trigger = triggers[i % len(triggers)]
        pattern = patterns[(i * 3) % len(patterns)]
        action = actions[(i * 5 + 1) % len(actions)]
        m1 = metrics[i % len(metrics)]
        m2 = metrics[(i + 2) % len(metrics)]
        m3 = metrics[(i + 4) % len(metrics)]
        out.append(f"### 案例 {i+1}\n")
        out.append(f"触发事件（案例{i+1}）：{trigger}\n")
        out.append(f"行为模式（案例{i+1}）：{pattern}\n")
        out.append(
            "分析路径：还原时间线 -> 区分事实与解释 -> 标注命理阶段压力 -> "
            f"以 {ph.thinker}（{ph.ideas}）提出关键追问 -> 设计可执行修正动作。\n"
        )
        out.append(f"行动方案（案例{i+1}）：{action}。\n")
        out.append(f"评估指标（案例{i+1}）：{m1}、{m2}、{m3}。\n")
        out.append(
            f"失败兜底（案例{i+1}）：若“{action}”执行失败，先复盘触发事件“{trigger}”与行为模式“{pattern}”，"
            "再替换策略，不得归因为“天命不可改”。\n\n"
        )
    return "".join(out)


def build_training_drills(top50: list[Philosopher], count: int = 180) -> str:
    tasks = [
        "命例重构",
        "冲突对话",
        "价值澄清",
        "风险决策",
        "职业转轨",
        "关系修复",
        "边界建构",
        "意义重建",
        "习惯塑造",
        "危机后复原",
    ]
    metrics = [
        "解释覆盖率",
        "证据密度",
        "动作清晰度",
        "复盘可追踪性",
        "替代方案完整度",
        "风险预案充分度",
    ]
    review_questions = [
        "你删掉了哪条听起来高级但无法落地的判断？",
        "你新增了哪条可验证的行为指标？",
        "你是否清晰区分了事实、推断和建议？",
        "你是否把“命不好”转译为“策略需修正”？",
        "你是否给出最小动作而不是宏大口号？",
        "你是否保留了竞争解释以降低偏误？",
    ]

    out = ["## 七、训练任务册\n\n"]
    for i in range(count):
        ph = top50[(i * 7) % len(top50)]
        task = tasks[i % len(tasks)]
        metric = metrics[i % len(metrics)]
        question = review_questions[(i * 3) % len(review_questions)]
        out.append(f"### 任务 {i+1}: {task}\n")
        out.append(f"理论锚点：{ph.thinker} - {ph.ideas}\n")
        out.append(
            f"记录结构（{task}/{ph.thinker}）：原叙事 -> 证据核验 -> 命理解读 -> 心理机制 -> 动作方案 -> 复盘修正。\n"
        )
        out.append(
            f"质量门槛（任务{i+1}）：至少2条竞争解释；至少1条可证伪条件；至少1条7日动作并绑定“{metric}”。\n"
        )
        out.append(f"复盘问题（{task}/{i+1}）：{question}\n\n")
    return "".join(out)


def ensure_target_length(text: str, target_chars: int, top50: list[Philosopher]) -> str:
    if len(text) >= target_chars:
        return text

    themes = ["事业", "关系", "家庭", "财富", "健康", "学习", "意义", "边界"]
    actions = ["证据回看", "假设对冲", "行为复测", "关系校验", "节律重建", "价值对齐"]
    out = [text, "## 八、增量迭代附录\n\n"]
    i = 0
    while len("".join(out)) < target_chars:
        ph = top50[i % len(top50)]
        theme = themes[(i * 2) % len(themes)]
        action = actions[i % len(actions)]
        metric_set = ["执行率", "冲突频率", "情绪振幅", "决策清晰度", "复盘质量", "边界稳定度"]
        out.append(f"### 迭代单元 {i+1}: {ph.thinker}\n")
        out.append(
            f"主题：{theme}；主动作：{action}。"
            f"使用“{ph.ideas}”生成三套解释（命理优先/心理优先/哲学优先），"
            "通过7天行为数据与1轮关系反馈比较解释力，保留可验证版本，淘汰堆术语版本。\n"
        )
        m1 = metric_set[i % len(metric_set)]
        m2 = metric_set[(i + 2) % len(metric_set)]
        m3 = metric_set[(i + 4) % len(metric_set)]
        out.append(
            f"记录字段：{theme}领域证据变化、{action}完成率、{m1}/{m2}/{m3}变化、下轮修正点#{i+1}。\n\n"
        )
        i += 1
    return "".join(out)


def generate_book(top50: list[Philosopher], target_chars: int) -> str:
    merged = "".join(
        [
            build_preface(),
            build_psychology_foundation(),
            build_philosophy_volume(top50),
            build_case_library(top50, count=220),
            build_training_drills(top50, count=180),
        ]
    )
    return ensure_target_length(merged, target_chars=target_chars, top50=top50)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate readable 500k role specification")
    parser.add_argument("--ref", default=str(PHILOSOPHY_REF_DEFAULT), help="Top50 philosophy markdown")
    parser.add_argument("--out", default=str(OUTPUT_DEFAULT), help="Output markdown path")
    parser.add_argument("--target-chars", type=int, default=TARGET_CHARS_DEFAULT, help="Minimum characters")
    args = parser.parse_args()

    ref_path = Path(args.ref)
    if not ref_path.exists():
        raise FileNotFoundError(f"Reference not found: {ref_path}")

    top50 = parse_top50(ref_path)
    if len(top50) < 20:
        raise RuntimeError(f"Failed to parse enough philosophers from {ref_path}")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text = generate_book(top50, target_chars=max(200_000, int(args.target_chars)))
    out_path.write_text(text, encoding="utf-8")
    print(f"Generated: {out_path}")
    print(f"Chars: {len(text)}")
    print(f"Philosophers: {len(top50)}")


if __name__ == "__main__":
    main()
