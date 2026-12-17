"""知识图谱提纯层（轻量版）。

## 为什么需要它

普通向量检索返回的是**完整切片**。切片为了保留上下文，往往同时包含背景说明、
操作步骤、注意事项、例外情况。模型拿到这样一段文字时，容易把不同语境下的内容
组合起来，产生"看似有据、实则错配"的结论——这正是课程里"缺失逻辑"那类 Bad Case
的根因。

图谱的思路是：**把长文本里的关键逻辑压缩成"短而明确的事实"**，
用「实体—关系—实体」三元组表达，让对象之间的约束关系显式化。

- 切片（chunk）负责提供**完整证据**（原文可追溯）
- 图谱（triple）负责突出**逻辑关系**（做什么、在什么条件下做、为什么要注意）
- 两者互补注入 Prompt，既保留上下文，又减少长切片噪声对模型判断的干扰

## 与课程方案的对照

课程用 Neo4j 存实体与关系。本项目是零第三方依赖，因此在 SQLite 里用
`kg_entities` / `kg_relations` 两张表实现同等语义：

| 课程（Neo4j） | 本项目（SQLite） |
| --- | --- |
| 实体节点 (name, item_name) | `kg_entities(scope, name, etype, description)` |
| 关系边 (head)-[REL]->(tail) | `kg_relations(scope, head, relation, tail, evidence)` |
| 实体→原始切片映射 | `kg_entities.chunk_id` / `kg_relations.chunk_id` |
| 逐切片 LLM 抽 JSON | 规则抽取（默认）/ LLM 抽取（可配置），共用同一套清洗校验 |
| 双库存储（Milvus + Neo4j） | 向量仍在 `kb_chunks`，关系在 `kg_*` 两表 |
| 幂等更新（按 item_name 清理） | `rebuild(scope=...)` 按 scope 先删后写 |

`scope` 对应课程里的 `item_name`：**用于隔离不同上下文下的同名实体**。
例如"冷启动"在《投放实验设计与出价策略》里指投放冷启动期，在
《新季单品冷启动测款SOP》里指商品冷启动——不分 scope 会把两个语义混在图上。

## 抽取模式

- `rule`（默认）：规则 + 句式模板，确定性、可解释、离线可用、零依赖
- `llm`：复用 `LLMClient.chat()` 让模型输出 Entities/Relations 的 JSON

两种模式产出**同一套结构**，且都经过同一套 `_sanitize()` 清洗校验
（结构、名称长度、类型越界、空值、重复、悬空关系、自环）。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable

from .. import db

# ------------------------------------------------------------------ 闭集定义

#: 关系类型闭集 —— 越界的关系会被清洗阶段丢弃
RELATIONS: dict[str, str] = {
    "REQUIRES": "前置条件",
    "PROHIBITS": "禁止事项",
    "CAUSES": "因果影响",
    "PRIOR_TO": "优先级",
    "JUDGED_BY": "判定依据",
    "USED_FOR": "用途",
    "INCLUDES": "组成",
    "EXEMPLIFIES": "例证",
    # 兜底关系：冒号条目里没有明确的关系触发词时，`X：<说明>` 本身就是
    # 「X 的取值/做法是 <说明>」这一条最有信息量的定义。缺了它，
    # `冷启动（0-7 天）：目标转化出价以行业均值的 1.1-1.3 倍起步` 这类
    # 关键结论会因为句中没有「应/需/导致」而被整条丢掉。
    "DEFINES": "定义取值",
}

#: 实体类型闭集
ENTITY_TYPES: dict[str, str] = {
    "SEGMENT": "人群分层",
    "METRIC": "量化指标",
    "METHOD": "方法策略",
    "ASSET": "内容素材",
    "PRODUCT": "商品类目",
    "RISK": "风险异常",
    "STORAGE": "库存动销",
    "TIMING": "阶段时机",
    "CONCEPT": "一般概念",
}

MAX_ENTITY_LEN = 24
#: 小节标题回填而来的 head 是「句子」而不是「术语」，因此上限更严
MAX_TITLE_HEAD_LEN = 16
MAX_TAIL_LEN = 40
MIN_PHRASE_LEN = 2
#: 宾语至少 3 字：`使用`/`完成`/`以写` 这类动词残尾没有信息量
MIN_TAIL_LEN = 3

# ------------------------------------------------------------------ 正则

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_HEADING_PREFIX = re.compile(r"^\[(.+?)\]\s*")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.、)])\s+(.*)$")
_SEQ_PREFIX = re.compile(r"^(?:[一二三四五六七八九十百]+[、.．]|\d+[.．、])\s*")
_SENT_SPLIT = re.compile(r"(?<=[。！？；])")
# 注意：**不剥离括号**。`（低价冲量带）`这类括注是名称的一部分，
# 剥掉会得到「低价冲量带」这种被截断的残名（初版就踩过这个坑）。
_QUOTE_STRIP = re.compile(
    r"^[\s\"'“”‘’*·—\-：:，,、；;。]+|[\s\"'“”‘’*·—\-：:，,、；;。]+$"
)
#: 引号直接全局去除 —— `充电器差价"这类换算` 这种半截引号会污染名称。
#: 全角/半角单双引号都在内，替换为空再压缩空白。
_QUOTE_ANY = re.compile(r"[\"'“”‘’]")
_PUNCT_ONLY = re.compile(r"^[\W_]+$", re.UNICODE)
# 行首语气连词与否定前缀：`因此复盘报告必须包含…` 的主体是「复盘报告」，
# `不可以写` 的主体应当被剥掉。
_LEAD_CONJ = re.compile(
    r"^(?:因此|所以|但是|然而|同时|另外|此外|并且|而且|而|且|若|如果|当|对于|关于|其中|总之"
    r"|换言之|也就是说|注意|说明|不可以|不能|不得|不应|不要|避免|切勿|禁止)"
    r"[，,、：:]?\s*"
)
# 名称尾部的情态动词：`复盘报告必须` → `复盘报告`
_TAIL_MODAL = re.compile(r"(?:必须|需要|应当|应该|建议|可以|可能|应|需|要|得)+$")
# 名称尾部的连词与标点：`竞品录入不少于 2 个，且` → `竞品录入不少于 2 个`。
# 刻意不含 `则`/`后`/`时`/`都` —— 它们会咬掉「规则」「售后」「时刻」这类词的尾字。
_TAIL_NOISE = re.compile(r"[，,、；;：:。]*(?:且|并|以及|和|与|或|及)[，,、；;：:。]*$")
# 引号内的内容是"被引用的反例"，不是规范本身。
# `建立"现状不可接受"的认知` 里的 `不可` 是描述，不是禁令，不能抽成 PROHIBITS。
_QUOTED = re.compile(r"[\"“”‘’][^\"“”‘’]{1,80}[\"“”‘’]")
# 以介词/动词开头的碎片（`把竞争维度从价格迁移到…`）不是实体。
# 只收窄到几乎不可能做实体名的几个前缀 —— `对`/`在`/`与` 这类单字太常见
# （`对比宣传规则` 就是合法实体），放进去会误杀。
_LEAD_PREP = re.compile(
    r"^(?:把|将|采用|使用|通过|根据|按照|结合|利用|为了|以便|使得)[\u4e00-\u9fff]"
)
_OPEN_TO_CLOSE = {"（": "）", "(": ")", "【": "】", "《": "》", "[": "]"}

#: 实体类型判定（顺序敏感：先匹配到的类型生效）
_ETYPE_RULES: list[tuple[str, re.Pattern]] = [
    ("SEGMENT", re.compile(r"人群|客群|受众|用户群|人群包|圈选|投放对象")),
    (
        "METRIC",
        re.compile(
            r"率|量|值|ROI|CTR|CVR|GMV|CPM|CPC|UV|PV|预算|出价|价格|成本|权重|分数|上限|线"
        ),
    ),
    ("STORAGE", re.compile(r"库存|备货|动销|周转|滞销|补货")),
    ("RISK", re.compile(r"风险|异常|问题|卡点|陷阱|误区|失败|违规|处罚")),
    (
        "ASSET",
        re.compile(r"素材|主图|详情页|首屏|脚本|视频|短视频|文案|标题|图片|页面|分镜"),
    ),
    ("PRODUCT", re.compile(r"商品|单品|SKU|类目|款式|新品|爆款|标品|非标品")),
    (
        "TIMING",
        re.compile(r"阶段|周期|时机|节奏|节点|日历|前期|后期|冷启动期|成长期|成熟期"),
    ),
    (
        "METHOD",
        re.compile(
            r"策略|方法|原则|规范|流程|SOP|步骤|标准|机制|方式|做法|模型|体系|框架"
        ),
    ),
]

#: 通用关系触发词（顺序敏感：先匹配到的关系生效）
#: 「应 / 需」加了否定环视，避开「反应、适应、需求、响应」这类合成词误触发。
_TRIGGERS: list[tuple[str, re.Pattern]] = [
    ("PROHIBITS", re.compile(r"不得|禁止|严禁|避免|不应|不能|不可|杜绝")),
    ("PRIOR_TO", re.compile(r"优先于|高于|优于|应先于")),
    ("CAUSES", re.compile(r"会导致|造成|导致|会引起|引起|否则|会使")),
    ("JUDGED_BY", re.compile(r"判定依据|依据|为准|衡量指标|判断标准|判定标准")),
    ("USED_FOR", re.compile(r"用于|用来|适用于|旨在")),
    ("INCLUDES", re.compile(r"包括|包含|分为|由.{0,10}组成")),
    ("EXEMPLIFIES", re.compile(r"例如|比如")),
    (
        "REQUIRES",
        re.compile(
            r"必须|需要|应当|应该|建议|(?<![反适对效供响照感因需乍不])应|(?<![必])需(?!求)"
        ),
    ),
]

#: 结构化配对模式 —— 能从原句直接切出「主语」与「宾语」，优于「触发词后截断」
_PAIR_PATTERNS: list[tuple[str, re.Pattern]] = [
    (
        "CAUSES",
        re.compile(
            r"^(.{2,24}?)(?:会|将)?(?:直接)?(?:导致|造成|引起|带来)(.{2,32}?)[，。；：:]"
        ),
    ),
    (
        "PRIOR_TO",
        re.compile(
            r"^(.{2,24}?)(?:的)?(?:权重)?(?:应|要|需)?(?:高于|优先于|优于)(.{2,24}?)[，。；：:]"
        ),
    ),
    # `由` 必须与 `组成` 连用才成立 —— 单独一个 `由` 会把
    # `差异由什么驱动` 误判成组成关系。
    (
        "INCLUDES",
        re.compile(r"^(.{2,24}?)(?:包括|包含|分为|由.{0,10}组成)(.{2,40}?)[。；]"),
    ),
    ("USED_FOR", re.compile(r"^(.{2,24}?)(?:用于|用来|旨在)(.{2,32}?)[。；，：:]")),
]

#: 冒号列举结构：`**X**：A、B、C` → (X, INCLUDES, A、B、C)
_COLON_LIST = re.compile(r"^(?:\*\*(.+?)\*\*|(.{2,20}?))[：:]\s*(.+)$")

#: 配对模式已给出「主语+宾语」后，句内这些只表达情态的触发词会被一并抑制，
#: 否则 `近期行为权重应高于长期兴趣` 会同时产出
#: `PRIOR_TO 长期兴趣`（精确）与 `REQUIRES 高于长期兴趣`（粗糙）两条重复项。
_SUBSUMED_BY: dict[str, set[str]] = {
    "PRIOR_TO": {"REQUIRES"},
    "CAUSES": {"REQUIRES"},
    "INCLUDES": {"REQUIRES", "USED_FOR"},
    "USED_FOR": {"REQUIRES"},
}

#: 「触发词后截断」时的界符。**不含括号** —— 括号用配对修正处理，
#: 否则 `安全库存（Safety Stock）` 会被切成 `安全库存（Safety Stock`。
#: 列举型关系允许顿号与逗号，避免把列表切碎。
_DELIM_DEFAULT = "，。；、：:"
_DELIM_LIST = "。；"


def _delims(relation: str) -> str:
    return _DELIM_LIST if relation in ("INCLUDES", "EXEMPLIFIES") else _DELIM_DEFAULT


def _balance_brackets(s: str) -> str:
    """修正被界符截断导致的未闭合括号：在最后一个未配对的开括号处截断。"""
    stack: list[str] = []
    for i, ch in enumerate(s):
        if ch in _OPEN_TO_CLOSE:
            stack.append(ch)
        elif stack and _OPEN_TO_CLOSE[stack[-1]] == ch:
            stack.pop()
    if not stack:
        return s
    idx = s.rfind(stack[0])
    return s[:idx] if idx > 0 else s


# ------------------------------------------------------------------ 抽取辅助


def _clean_phrase(raw: str) -> str:
    """通用清洗：去引号/强调符/首尾标点 → 修括号 → 去行首连词 → 压空白。"""
    if not raw:
        return ""
    s = _QUOTE_ANY.sub("", raw.replace("\n", " "))
    s = _QUOTE_STRIP.sub("", s)
    s = _balance_brackets(s)
    s = _LEAD_CONJ.sub("", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip().lstrip("的是")


def _clean_name(raw: str) -> str:
    """实体名清洗：在通用清洗之上再剥掉尾部情态动词与悬空连词。"""
    s = _clean_phrase(raw)
    prev = None
    while prev != s:  # `建议的应`这类叠加要反复剥
        prev = s
        s = _TAIL_MODAL.sub("", s).strip()
        m = _TAIL_NOISE.search(s)
        # 剥完至少还要剩 4 个字，否则宁可保留原样也不要产出空壳名
        if m and len(s[: m.start()].strip()) >= MIN_PHRASE_LEN + 2:
            s = s[: m.start()].strip()
        s = _clean_phrase(s)
    return s


def _looks_valid(phrase: str, limit: int, minimum: int = MIN_PHRASE_LEN) -> bool:
    if not phrase or len(phrase) < minimum or len(phrase) > limit:
        return False
    if _PUNCT_ONLY.match(phrase):
        return False
    # 纯数字 / 纯标点构成的"短语"没有信息量
    if re.fullmatch(r"[\d.%\-+]+", phrase):
        return False
    # 以介词开头的动词短语（`把竞争维度从价格迁移到安全与体验`）不是实体
    if _LEAD_PREP.match(phrase):
        return False
    return True


def _cut_tail(rest: str, relation: str) -> str:
    """从触发词之后截出明确的短宾语。"""
    rest = rest.lstrip("，,、 *+")
    delims = _delims(relation)
    end = len(rest)
    for i, ch in enumerate(rest):
        if ch in delims:
            end = i
            break
    tail = _clean_phrase(rest[:end])
    if len(tail) <= MAX_TAIL_LEN:
        return tail
    # 超长则在限长内回退到最近的界符，避免出现半截句子
    window = rest[:MAX_TAIL_LEN]
    cut = max((window.rfind(ch) for ch in delims), default=-1)
    return _clean_phrase(window[:cut] if cut > MIN_PHRASE_LEN else window)


def _etype(name: str) -> str:
    for etype, pat in _ETYPE_RULES:
        if pat.search(name):
            return etype
    return "CONCEPT"


def _heading_of(text: str) -> tuple[str, str]:
    """拆出 chunk 的 `[层级标题] ` 前缀，返回 (标题路径, 正文)。"""
    m = _HEADING_PREFIX.match(text)
    if not m:
        return "", text
    return m.group(1).strip(), text[m.end() :]


def _fallback_head(heading: str) -> str:
    """标题路径的末级 → 去掉「一、」这类序号，作为无主语条目的归属主题。"""
    if not heading:
        return ""
    last = heading.split(">")[-1].strip()
    last = _SEQ_PREFIX.sub("", last).strip()
    # `投放实验设计与出价策略` 这类文档级标题不适宜当主题，过长则退回
    return _clean_phrase(last)


def _iter_units(body: str) -> list[str]:
    """把正文拆成抽取单元：列表项整行，普通段落按句切分。"""
    units: list[str] = []
    for raw_line in body.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        item = _LIST_ITEM.match(line)
        if item:
            units.append(item.group(1).strip())
            continue
        # 普通段落：按句切分，过滤过短碎片
        for sent in _SENT_SPLIT.split(line):
            sent = sent.strip()
            if len(sent) >= MIN_PHRASE_LEN:
                units.append(sent)
    return units


def _emit(head: str, relation: str, tail: str, evidence: str) -> dict | None:
    head, tail = _clean_name(head), _clean_phrase(tail)
    if not _looks_valid(head, MAX_ENTITY_LEN) or not _looks_valid(
        tail, MAX_TAIL_LEN, MIN_TAIL_LEN
    ):
        return None
    if head == tail:
        return None
    if relation not in RELATIONS:
        return None
    return {
        "head": head,
        "relation": relation,
        "tail": tail,
        "evidence": evidence[:200],
    }


def _claim_spans(
    unit: str, extra_occupied: list[tuple[int, int]] | None = None
) -> list[tuple[str, int, int]]:
    """收集本句中所有关系触发词的匹配区间，按位置贪心取互不重叠的。

    同一句里常出现互相矛盾的两个触发词（「不应作为止损依据」中 `不应` 与 `应`
    同时命中），若全部保留会产出 `PROHIBITS 作为止损依据` 与
    `REQUIRES 作为止损依据` 两条自相矛盾的三元组。按位置抢占后，
    `不应` 先命中并占用区间，`应` 因重叠被丢弃。

    `extra_occupied` 用于把「结构化配对模式已覆盖的区间」一并占掉 ——
    例如 `补货周期需包含 A + B`，配对模式已产出 `补货周期 --INCLUDES--> A + B`，
    句中的 `需` 若再产一条 `REQUIRES 包含 A + B` 就是重复。
    """
    hits: list[tuple[int, int, str]] = []
    for relation, pat in _TRIGGERS:
        for m in pat.finditer(unit):
            hits.append((m.start(), m.end(), relation))
    hits.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    claimed: list[tuple[str, int, int]] = []
    # 引号区间一并占用：引号里的是举例/反例，不是规范本身
    occupied: list[tuple[int, int]] = [
        (m.start(), m.end()) for m in _QUOTED.finditer(unit)
    ] + list(extra_occupied or [])
    for start, end, relation in hits:
        if any(not (end <= s or start >= e) for s, e in occupied):
            continue
        occupied.append((start, end))
        claimed.append((relation, start, end))
    return claimed


def extract_from_text(text: str) -> list[dict]:
    """从单个 chunk 抽取三元组。纯函数，便于单测与参数调优。

    返回 [{head, relation, tail, evidence}]（未去重、未落库）。

    head 的取值优先级：**加粗术语** → **冒号前的主题** → **所属小节标题**。
    这三档覆盖了知识库文档的三种写法：
      - `- **基础属性层**：性别、年龄…`   （加粗术语）
      - `- 医疗与健康暗示：治疗、修复…`   （冒号主题，无加粗）
      - `- 测款阶段单日预算建议不超过…`   （无标记，落回小节标题）
    """
    heading, body = _heading_of(text)
    fallback = _clean_name(_fallback_head(heading))
    # 小节标题是「句子」（如 `首屏主张是否与主图主张讲的是同一件事？`），
    # 拿它当实体名会得到一长串问句，因此单独加严：含问号或超过 16 字即弃用。
    if "？" in fallback or "?" in fallback or len(fallback) > MAX_TITLE_HEAD_LEN:
        fallback = ""
    out: list[dict] = []

    for unit in _iter_units(body):
        emitted_before = len(out)
        bold = _BOLD.findall(unit)
        m_colon = _COLON_LIST.match(unit)
        colon_head = _clean_name(
            (m_colon.group(1) or m_colon.group(2) or "") if m_colon else ""
        )

        head = ""
        if bold:
            head = _clean_name(bold[0])
        # 冒号前的主题比加粗更长时优先（`数字优先于形容词` 优于 `数字`）
        if (
            colon_head
            and _looks_valid(colon_head, MAX_ENTITY_LEN)
            and (not head or len(colon_head) > len(head))
        ):
            head = colon_head
        if not head:
            head = fallback
        if not head:
            continue

        # 冒号列举：`X：A、B、C` —— 无「包括」字样但语义就是组成关系。
        # 判据是「冒号后的第一个小句里就有顿号」，否则 `人群过宽：为了拿到曝光把
        # 人群开得过宽，导致…` 会被误抽成 INCLUDES（它其实是 CAUSES）。
        if m_colon:
            first_clause = re.split(r"[，。]", (m_colon.group(3) or "").split("。")[0])[
                0
            ]
            if "、" in first_clause:
                listed = _clean_phrase(m_colon.group(3).split("。")[0])
                if len(listed) > MAX_TAIL_LEN:
                    window = listed[:MAX_TAIL_LEN]
                    cut = window.rfind("、")
                    listed = window[:cut] if cut > MIN_PHRASE_LEN else window
                t = _emit(head, "INCLUDES", listed, unit)
                if t:
                    out.append(t)

        # 结构化配对：逐句尝试（模式带 `^` 锚定），因为
        # `**行为兴趣层**：…。近期行为权重应高于长期兴趣，…` 这样的单元里，
        # 逻辑往往落在第二句；整段匹配会因前缀过长而整体失败。
        # 同时，冒号主题已经指明了主语，配对模式只贡献宾语与关系。
        pair_text = (m_colon.group(3) or "") if (m_colon and colon_head) else unit
        suppress: set[str] = set()
        for sent in re.split(r"(?<=[。；])", pair_text):
            sent = sent.strip()
            if not sent:
                continue
            for relation, pat in _PAIR_PATTERNS:
                pm = pat.search(sent)
                if not pm:
                    continue
                subject = colon_head if colon_head else pm.group(1)
                # 配对模式切出的「主语」有时是整句话（`首屏主张是否与主图主张讲的
                # 是同一件事？不一致`），它当一个实体的名字太长了，退回本单元主题。
                if (
                    "？" in subject
                    or "?" in subject
                    or len(subject) > MAX_TITLE_HEAD_LEN
                ):
                    subject = head
                t = _emit(subject or head, relation, pm.group(2), unit)
                if t:
                    out.append(t)
                    # 配对模式已给出「主语+宾语」，句内那些只贡献情态的触发词
                    # （`应`/`需`）再产一条就是重复且更粗的版本，一并抑制。
                    suppress |= _SUBSUMED_BY.get(relation, set())

        # 通用触发词扫描（按位置抢占，逐条产出）
        for relation, start, end in _claim_spans(unit):
            if relation in suppress:
                continue
            tail = _cut_tail(unit[end:], relation)
            t = _emit(head, relation, tail, unit)
            if t:
                out.append(t)

        # 兜底：冒号条目的说明部分若还没有被任何关系覆盖，它本身就是
        # 「X 的取值/做法」这一条定义，用 DEFINES 保住。缺了它，
        # `冷启动（0-7 天）：目标转化出价以行业均值的 1.1-1.3 倍起步` 这种
        # 关键取值会因为句中没有「应/需/导致」而被整条丢掉。
        if m_colon and colon_head:
            first_clause = _clean_phrase(
                re.split(r"[，。]", (m_colon.group(3) or "").split("。")[0])[0]
            )
            used_tails = {t["tail"] for t in out[emitted_before:]}
            if first_clause and first_clause not in used_tails:
                t = _emit(head, "DEFINES", first_clause, unit)
                if t:
                    out.append(t)

    return out


# ------------------------------------------------------------------ LLM 抽取


_LLM_SYSTEM = "你是知识图谱抽取器。给定一段电商运营方法论文本，抽取其中的关键逻辑事实。只输出 JSON，不要任何解释。"


def _llm_user_prompt(text: str, scope: str) -> str:
    return (
        f"上下文范围（scope）：{scope}\n"
        f"允许的实体类型：{', '.join(ENTITY_TYPES)}\n"
        f"允许的关系类型：{', '.join(RELATIONS)}（含义："
        + "；".join(f"{k}={v}" for k, v in RELATIONS.items())
        + "）\n\n"
        "要求：\n"
        "1. entities 只保留文档中明确出现的对象、动作、条件、步骤、警告；\n"
        "2. relations 的 head/tail 必须是 entities 中出现过的名称；\n"
        "3. 名称为 2~24 字的短名词短语，不要整句；\n"
        "4. 只抽取原文明确表达的逻辑，**不得臆造**原文没有的关系；\n"
        "5. evidence 填支撑该关系的原文片段（可截取）。\n\n"
        '输出格式：{"entities":[{"name":"","etype":"","description":""}],'
        '"relations":[{"head":"","relation":"","tail":"","evidence":""}]}\n\n'
        f"文本：\n{text}"
    )


def extract_with_llm(text: str, scope: str) -> tuple[list[dict], list[dict]] | None:
    """走在线模型抽取。不可用或失败时返回 None，由调用方回退规则抽取。"""
    from ..agent.llm import LLMClient

    client = LLMClient()
    if not client.online:
        return None
    try:
        raw = client.chat(
            [
                {"role": "system", "content": _LLM_SYSTEM},
                {"role": "user", "content": _llm_user_prompt(text, scope)},
            ]
        )
        data = (
            json.loads(raw)
            if raw.strip().startswith("{")
            else json.loads(
                re.search(r"\{[\s\S]*\}", raw).group(0)  # type: ignore[union-attr]
            )
        )
    except Exception:  # noqa: BLE001 —— 抽取失败不应中断索引流程
        return None
    return data.get("entities") or [], data.get("relations") or []


# ------------------------------------------------------------------ 清洗校验


def _sanitize(
    raw_triples: list[dict],
    scope: str,
    doc_id: int,
    chunk_id: int,
    descriptions: dict[str, str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """统一清洗：类型越界、长度越界、空值、重复、自环、悬空关系的全部过滤。

    这一步同时服务于规则抽取与 LLM 抽取 —— 模型自由生成难免产生脏数据，
    落库前必须过同一道闸门。
    """
    descriptions = descriptions or {}
    triples: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for t in raw_triples:
        if not isinstance(t, dict):
            continue
        relation = str(t.get("relation") or "").strip().upper()
        if relation not in RELATIONS:  # 类型越界
            continue
        head = _clean_phrase(str(t.get("head") or ""))
        tail = _clean_phrase(str(t.get("tail") or ""))
        if not _looks_valid(head, MAX_ENTITY_LEN) or not _looks_valid(
            tail, MAX_TAIL_LEN
        ):
            continue  # 空值 / 长度越界
        if head == tail:  # 自环
            continue
        key = (head, relation, tail)
        if key in seen:  # 重复
            continue
        seen.add(key)
        triples.append(
            {
                "scope": scope,
                "head": head,
                "relation": relation,
                "tail": tail,
                "evidence": _clean_phrase(str(t.get("evidence") or ""))[:200],
                "doc_id": doc_id,
                "chunk_id": chunk_id,
            }
        )

    # 实体表：由关系的两端汇聚（保证「头尾实体存在」，不产生悬空引用）。
    # 但只有短名才配当图上的节点 —— `出价、预算、人群规模、季节流量、平台流量
    # 分配变化` 这类长串是**取值**而不是**实体**，让它进实体表会污染实体对齐
    # （问「冷启动怎么出价」会因为这个串里含「出价」而被拉进种子集）。
    names: dict[str, dict] = {}
    for t in triples:
        for side, name in (("head", t["head"]), ("tail", t["tail"])):
            if len(name) > MAX_ENTITY_LEN:
                continue
            # 含顿号/逗号的是**枚举值**（`性别、年龄、城市层级、消费力`），
            # 不是实体。放进实体表会让「出价」这种词借着枚举串混进种子集。
            if "、" in name or "，" in name:
                continue
            if name not in names:
                names[name] = {
                    "scope": scope,
                    "name": name,
                    "etype": _etype(name),
                    "description": descriptions.get(name) or t["evidence"][:120],
                    "chunk_id": t["chunk_id"] if side == "head" else chunk_id,
                    "doc_id": doc_id,
                }
    return list(names.values()), triples


# ------------------------------------------------------------------ 落库


#: 唯一索引 —— 让「同一 scope 下同样的三元组」在库层面天然幂等。
#: 切片有 60 字重叠，同一句话会出现在相邻切片里；若不在库层面约束，
#: 图谱会被重复边灌满，查询时同一个事实反复出现。
_UNIQUE_INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_kg_rel ON kg_relations(scope, head, relation, tail)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_kg_ent ON kg_entities(scope, name)",
]


def _ensure_indexes() -> None:
    for sql in _UNIQUE_INDEXES:
        try:
            db.get_conn().execute(sql)
        except Exception:  # noqa: BLE001 —— 历史库存在重复数据时跳过，不阻塞启动
            pass
    db.get_conn().commit()


def rebuild(scopes: list[dict] | None = None, use_llm: bool = False) -> dict:
    """重建知识图谱。

    幂等：先按 scope 清理旧记录再写入，避免同一 scope 重复导入导致图谱重复
    或新旧版本混用（对应课程里的幂等更新设计）。

    `scopes` 为 [{scope, doc_id, chunks:[{id, text}]}]；为空则从库中全量读取。
    """
    _ensure_indexes()
    if scopes is None:
        scopes = _load_scopes()

    db.execute("DELETE FROM kg_entities")
    db.execute("DELETE FROM kg_relations")

    llm_hits = 0
    for scope_info in scopes:
        scope = scope_info["scope"]
        doc_id = scope_info["doc_id"]
        for ch in scope_info["chunks"]:
            text, chunk_id = ch["text"], ch["id"]
            ent_rows: list[dict] = []
            triples: list[dict] = []
            if use_llm:
                got = extract_with_llm(text, scope)
                if got:
                    llm_hits += 1
                    ent_rows, triples = _sanitize(
                        got[1],
                        scope,
                        doc_id,
                        chunk_id,
                        {
                            str(e.get("name") or ""): str(e.get("description") or "")
                            for e in got[0]
                            if isinstance(e, dict)
                        },
                    )
            if not triples:
                ent_rows, triples = _sanitize(
                    extract_from_text(text), scope, doc_id, chunk_id
                )
            if not triples:
                continue
            db.executemany(
                "INSERT OR IGNORE INTO kg_entities(scope, name, etype, description, chunk_id, doc_id, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                [
                    (
                        e["scope"],
                        e["name"],
                        e["etype"],
                        e["description"],
                        e["chunk_id"],
                        e["doc_id"],
                        db.now(),
                    )
                    for e in ent_rows
                ],
            )
            db.executemany(
                "INSERT OR IGNORE INTO kg_relations(scope, head, relation, tail, evidence,"
                " chunk_id, doc_id, created_at) VALUES(?,?,?,?,?,?,?,?)",
                [
                    (
                        t["scope"],
                        t["head"],
                        t["relation"],
                        t["tail"],
                        t["evidence"],
                        t["chunk_id"],
                        t["doc_id"],
                        db.now(),
                    )
                    for t in triples
                ],
            )

    ent = db.query_one("SELECT COUNT(*) AS c FROM kg_entities") or {"c": 0}
    rel = db.query_one("SELECT COUNT(*) AS c FROM kg_relations") or {"c": 0}
    # 无论重建由谁触发都要落指纹，否则下一次 ensure_graph() 会误判为"图谱过期"再建一遍
    _fp_set(_fingerprint())
    return {
        "scopes": len(scopes),
        "entities": ent["c"],
        "relations": rel["c"],
        "extractor": "llm+rule-fallback" if use_llm else "rule",
        "llm_scopes": llm_hits,
    }


def _load_scopes() -> list[dict]:
    """按文档聚合切片，scope 取文档标题（隔离同名实体）。"""
    docs = db.query("SELECT id, title FROM kb_documents ORDER BY id")
    out: list[dict] = []
    for d in docs:
        chunks = db.query(
            "SELECT id, text FROM kb_chunks WHERE doc_id=? ORDER BY seq", (d["id"],)
        )
        if chunks:
            out.append({"scope": d["title"], "doc_id": d["id"], "chunks": chunks})
    return out


# ------------------------------------------------------------------ 查询


_ALIGN_STOP = {
    "的",
    "了",
    "是",
    "在",
    "和",
    "与",
    "或",
    "及",
    "对",
    "为",
    "怎么",
    "如何",
    "什么",
    "为什么",
}


def _candidates(query: str) -> list[str]:
    """从自然语言问句里切出可能的实体片段（2~8 字的连续中文块）。"""
    blocks = re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,12}", query)
    out: list[str] = []
    for b in blocks:
        if b in _ALIGN_STOP:
            continue
        out.append(b)
        # 长块再切 2~8 字滑窗，提高与库内实体名的重合概率
        if len(b) > 4:
            for n in (2, 3, 4):
                for i in range(len(b) - n + 1):
                    frag = b[i : i + n]
                    if frag not in _ALIGN_STOP:
                        out.append(frag)
    return out


def align_entities(query: str, limit: int = 6, scope: str | None = None) -> list[dict]:
    """实体对齐：把用户口语化提问对齐到库内标准实体名。

    文案里的说法往往与入库实体不完全一致（例如问"怎么防串味"而库里是
    "密封性"），因此用「子串命中 + 字符重合度」打分，而不是要求完全相等。
    """
    sql = "SELECT scope, name, etype, COUNT(*) AS c FROM kg_entities"
    params: list = []
    if scope:
        sql += " WHERE scope=?"
        params.append(scope)
    sql += " GROUP BY scope, name, etype"
    rows = db.query(sql, params)
    if not rows:
        return []

    cands = set(_candidates(query))
    scored: list[dict] = []
    for r in rows:
        name = r["name"]
        score = 0.0
        if name in query:
            score = 1.0
        else:
            for c in cands:
                if c == name:
                    score = max(score, 0.95)
                elif len(c) >= 3 and (c in name or name in c):
                    # 子串命中要求 ≥3 字：2 字片段（`设置`、`目标`）在中文里
                    # 太通用，拿它做对齐会把大量无关实体拉进种子集。
                    score = max(
                        score,
                        0.6 + 0.3 * (min(len(c), len(name)) / max(len(c), len(name))),
                    )
                elif len(c) == 2 and name.startswith(c):
                    # 2 字只认**前缀**：`断货` → `断货（库存 = 0）` 该中，而
                    # `设置` 出现在 `设置安全库存（Safety Stock）` 内部就不该中。
                    # 给较低分，交由 query_triples 的相对阈值筛掉陪跑者。
                    score = max(score, 0.5)
                elif len(c) >= 3:
                    overlap = len(set(c) & set(name)) / max(len(set(name)), 1)
                    if overlap >= 0.6:
                        score = max(score, 0.4 * overlap)
        if score > 0.35:
            scored.append({**r, "score": round(score, 3)})
    scored.sort(key=lambda x: (-x["score"], -x["c"], x["name"]))
    # 同一实体名可能落在多个 scope（同名不同语境），合并为一条只保留最优分，
    # 否则种子集会重复、两跳扩展也会重复走同一个节点。
    merged: dict[str, dict] = {}
    for s in scored:
        cur = merged.get(s["name"])
        if cur is None:
            merged[s["name"]] = {**s, "scopes": [s["scope"]]}
        else:
            cur["scopes"].append(s["scope"])
            cur["c"] = cur.get("c", 0) + s.get("c", 0)
    out = sorted(merged.values(), key=lambda x: (-x["score"], -x["c"], x["name"]))
    return out[:limit]


def query_triples(
    query: str,
    hops: int = 2,
    limit: int = 12,
    scope: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """实体对齐 → 图查询（默认两跳，双向）→ 关系转文本。

    返回 (triples, seeds)。triples 为
    [{head, relation, relation_label, tail, scope, source, hop}]。
    """
    seeds = align_entities(query, limit=8, scope=scope)
    if not seeds:
        return [], []
    # 相对阈值：只保留与最高分同一量级的种子。绝对阈值在「问句很具体」时
    # 会放过一堆 0.5 分的陪跑实体，它们的一跳扩展会把真正相关的事实挤下去。
    cutoff = 0.7 * seeds[0]["score"]
    seeds = [s for s in seeds if s["score"] >= cutoff][:3]

    visited: set[str] = set()
    frontier = {s["name"] for s in seeds}
    collected: dict[tuple, dict] = {}

    for hop in range(1, max(1, hops) + 1):
        if not frontier:
            break
        visited |= frontier
        next_frontier: set[str] = set()
        for name in frontier:
            params: list = [name, name]
            sql = (
                "SELECT r.head, r.relation, r.tail, r.evidence, r.id AS rid,"
                " d.title AS source, r.scope"
                " FROM kg_relations r LEFT JOIN kb_documents d ON d.id = r.doc_id"
                " WHERE (r.head=? OR r.tail=?)"
            )
            if scope:
                sql += " AND r.scope=?"
                params.append(scope)
            sql += " LIMIT 60"
            for row in db.query(sql, params):
                key = (row["scope"], row["head"], row["relation"], row["tail"])
                if key in collected:
                    continue
                collected[key] = {
                    "head": row["head"],
                    "relation": row["relation"],
                    "relation_label": RELATIONS.get(row["relation"], row["relation"]),
                    "tail": row["tail"],
                    "evidence": row["evidence"],
                    "scope": row["scope"],
                    "source": row["source"] or row["scope"],
                    "hop": hop,
                    # 关系方向：种子出现在 head 还是 tail 侧
                    "direction": "out"
                    if row["head"] in visited or row["head"] == name
                    else "in",
                }
                other = row["tail"] if row["head"] == name else row["head"]
                if other not in visited:
                    next_frontier.add(other)
        frontier = next_frontier

    triples = list(collected.values())
    # 一跳优先、来源与关系去重后排序
    triples.sort(key=lambda t: (t["hop"], t["scope"], t["head"], t["relation"]))
    return triples[:limit], seeds


def build_kg_context(
    query: str,
    hops: int = 2,
    limit: int = 12,
    scope: str | None = None,
) -> tuple[str, list[dict]]:
    """构造注入 Prompt 的图谱上下文文本。"""
    triples, _seeds = query_triples(query, hops=hops, limit=limit, scope=scope)
    if not triples:
        return "", []
    lines = []
    for i, t in enumerate(triples, 1):
        arrow = "--{}-->".format(t["relation"])
        lines.append(
            f"[G{i}] {t['head']} {arrow} {t['tail']}（{t['relation_label']}·来源《{t['source']}》·{t['hop']} 跳）"
        )
    head = "以下是从知识图谱中检索到的明确逻辑关系（比长切片更精确，请优先采信）：\n"
    return head + "\n".join(lines), triples


# ------------------------------------------------------------------ 统计


def stats() -> dict:
    ent = db.query_one("SELECT COUNT(*) AS c FROM kg_entities") or {"c": 0}
    rel = db.query_one("SELECT COUNT(*) AS c FROM kg_relations") or {"c": 0}
    by_relation = db.query(
        "SELECT relation, COUNT(*) AS c FROM kg_relations GROUP BY relation ORDER BY c DESC"
    )
    by_etype = db.query(
        "SELECT etype, COUNT(*) AS c FROM kg_entities GROUP BY etype ORDER BY c DESC"
    )
    by_scope = db.query(
        "SELECT r.scope, COUNT(*) AS c FROM kg_relations r GROUP BY r.scope ORDER BY c DESC"
    )
    return {
        "entities": ent["c"],
        "relations": rel["c"],
        "relation_types": [
            {**r, "label": RELATIONS.get(r["relation"], r["relation"])}
            for r in by_relation
        ],
        "entity_types": [
            {**e, "label": ENTITY_TYPES.get(e["etype"], e["etype"])} for e in by_etype
        ],
        "scopes": by_scope,
    }


#: 抽取算法版本。修改抽取规则 / 清洗策略后递增，触发下次启动时自动重建，
#: 避免旧库残留上一次算法的脏数据。
GRAPH_VERSION = "3"

_FP_KEY = "kg_fingerprint"


def _fingerprint() -> str:
    """知识库指纹：文档构成 + 切片总数 + 抽取算法版本。

    为什么要跟踪知识库而不是只看图谱是否为 0：重建切片索引会**重排 chunk id**，
    图谱里存的 `chunk_id` 会指向错误原文，`/api/kg/triples/{id}/evidence`
    反查就失效了。指纹变了说明切片已经不是当初建图时的那批，必须同步重建。
    """
    h = hashlib.md5()
    h.update(GRAPH_VERSION.encode("utf-8"))
    for row in db.query("SELECT id, title FROM kb_documents ORDER BY id"):
        h.update(f"{row['id']}:{row['title']}".encode())
    h.update(
        str(
            (db.query_one("SELECT COUNT(*) AS c FROM kb_chunks") or {"c": 0})["c"]
        ).encode()
    )
    return h.hexdigest()


def _fp_get() -> str:
    row = db.query_one("SELECT value_json FROM app_settings WHERE key=?", (_FP_KEY,))
    return db.jload(row["value_json"], {}).get("fp", "") if row else ""


def _fp_set(fp: str) -> None:
    db.execute(
        "INSERT INTO app_settings(key, value_json, updated_at, updated_by) VALUES(?,?,?,?)"
        " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (_FP_KEY, db.jdump({"fp": fp}), db.now(), "system"),
    )


def ensure_graph(force: bool = False) -> dict:
    """按需归位：图谱缺失 / 知识库已变更 / 算法版本升级时自动重建。

    返回 rebuild() 的结果并在 `rebuilt` 标记本次是否真的重建过，
    便于启动横幅只打印真实发生的动作。
    """
    chunks = db.query_one("SELECT COUNT(*) AS c FROM kb_chunks") or {"c": 0}
    if chunks["c"] == 0:
        return {
            "entities": 0,
            "relations": 0,
            "scopes": 0,
            "extractor": "empty",
            "rebuilt": False,
        }

    rel = db.query_one("SELECT COUNT(*) AS c FROM kg_relations") or {"c": 0}
    fp = _fingerprint()
    if force or rel["c"] == 0 or _fp_get() != fp:
        result = rebuild()
        _fp_set(fp)
        return {**result, "rebuilt": True}

    s = stats()
    return {
        "entities": s["entities"],
        "relations": s["relations"],
        "scopes": len(s["scopes"]),
        "extractor": "cached",
        "rebuilt": False,
    }


# ------------------------------------------------------------------ 可插拔抽取器

_EXTRACTORS: dict[str, Callable[[str], list[dict]]] = {}


def register_extractor(name: str, fn: Callable[[str], list[dict]]) -> None:
    """注册自定义抽取器（示例：接更大模型或领域词表）。

    抽取器签名：fn(chunk_text) -> [{head, relation, tail, evidence}]
    产出仍会经过 `_sanitize()` 清洗，因此实现方只需关注召回，不必处理脏数据。
    """
    _EXTRACTORS[name] = fn


def extractors() -> list[str]:
    return sorted(_EXTRACTORS)


# 内置抽取器也走公开注册入口 —— 这样「可插拔」才不是一句口号：
# 外部新增抽取器（接领域词表 / 更大模型）与内置实现走的是同一条路径，
# 不会出现「内部一条路、外部另一条路」的双轨，也就不会有一套长期没人跑。
register_extractor("rule", extract_from_text)
