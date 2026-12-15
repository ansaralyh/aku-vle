"""Pick the best SCORM / Storyline answer from the question and course text."""

from __future__ import annotations

import re
from typing import Iterable

from quiz_handler import relevant_passages

EXTRACT_QUESTION_JS = r"""
() => {
  const clean = (value) => (value || "").replace(/\s+/g, " ").trim();
  const bodyText = clean(document.body.innerText || "");
  let question = "";
  const qInBody = bodyText.match(/([^\n]{15,500}\?)/);
  if (qInBody) {
    question = qInBody[1];
  }
  const review = bodyText.match(/Let's Review\s*([\s\S]{0,600}?\?)/i);
  if (review) {
    question = clean(review[1]);
  }

  const options = [];
  const radios = Array.from(document.querySelectorAll('input[type="radio"]'));
  radios.forEach((input, index) => {
    const label = input.labels && input.labels[0] ? input.labels[0] : input.closest("label");
    let text = label ? clean(label.innerText) : clean(input.getAttribute("aria-label") || "");
    if (!text) {
      text = clean((input.parentElement && input.parentElement.innerText) || "");
    }
    text = text.replace(/^\d+[\.\)]\s*/, "");
    if (text) {
      options.push({ index, id: input.id || "", text });
    }
  });

  if (!options.length) {
    const lines = bodyText.split("\n").map(clean).filter(Boolean);
    for (const line of lines) {
      const numbered = line.match(/^(\d+)[\.\)]\s+(.{2,220})$/);
      if (numbered) {
        options.push({ index: options.length, id: "", text: numbered[2] });
      }
    }
  }

  const hasSubmit = /submit|check|done/i.test(bodyText)
    || !!document.querySelector('button, [role="button"], input[type="submit"]');

  return { question, options, hasSubmit };
}
"""

CLICK_ANSWER_JS = r"""
(payload) => {
  const { index, id, text } = payload;
  const needle = (text || "").replace(/\s+/g, " ").trim();
  if (needle.length >= 2) {
    const all = Array.from(document.querySelectorAll(
      '[role="radio"], [tabindex="0"], button, [role="button"], div, span, p, li, label'
    ));
    for (const el of all) {
      const t = (el.innerText || "").replace(/\s+/g, " ").trim();
      if (!t || t.length > needle.length + 40) continue;
      if (t === needle || t.includes(needle) || needle.includes(t)) {
        const rect = el.getBoundingClientRect();
        if (rect.width < 12 || rect.height < 8) continue;
        el.click();
        return { clicked: true, mode: "text-match" };
      }
    }
  }
  if (id) {
    const byId = document.getElementById(id);
    if (byId) {
      byId.click();
      return { clicked: true, mode: "radio-id" };
    }
  }
  const radios = Array.from(document.querySelectorAll('input[type="radio"]'));
  if (radios[index]) {
    radios[index].click();
    return { clicked: true, mode: "radio-index" };
  }
  const lines = (document.body.innerText || "").split("\n");
  const targetPrefix = String(index + 1) + ".";
  const clickables = Array.from(
    document.querySelectorAll('[role="radio"], [tabindex="0"], button, [role="button"], div, span, li, p')
  );
  for (const el of clickables) {
    const t = (el.innerText || "").replace(/\s+/g, " ").trim();
    if (t.startsWith(targetPrefix) || t.match(new RegExp("^" + (index + 1) + "[\\).]\\s"))) {
      el.click();
      return { clicked: true, mode: "text-block" };
    }
  }
  return { clicked: false };
}
"""

CLICK_SUBMIT_JS = r"""
() => {
  const words = /\b(submit|check|done|ok)\b/i;
  const nodes = Array.from(document.querySelectorAll('button, [role="button"], input[type="submit"], input[type="button"]'));
  for (const el of nodes) {
    const t = (el.innerText || el.value || el.getAttribute("aria-label") || "").trim();
    if (!words.test(t)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) continue;
    el.click();
    return { clicked: true, label: t.slice(0, 40) };
  }
  return { clicked: false };
}
"""

# Question themes common in IPSG / safe surgery training.
_TOPIC_RULES: list[tuple[re.Pattern[str], re.Pattern[str], int]] = [
    (
        re.compile(r"informed consent|unconscious|under 18|minor", re.I),
        re.compile(r"next of kin|surrogate|legally authorized|guardian", re.I),
        60,
    ),
    (
        re.compile(r"time out|before (skin )?incision|sign in", re.I),
        re.compile(r"entire team|all members|pause|confirm|correct patient|site", re.I),
        40,
    ),
    (
        re.compile(r"who (performs|should mark|marks)|person perform", re.I),
        re.compile(r"performing the procedure|who will perform|surgeon|involved in the procedure", re.I),
        55,
    ),
    (
        re.compile(r"when (to|should).{0,20}mark|how .{0,12}when to mark|before (sedation|anesthesia)", re.I),
        re.compile(r"awake|before (anesthesia|sedation)|indelible|will not wash|patient involved", re.I),
        40,
    ),
    (
        re.compile(r"antibiotic|prophylaxis", re.I),
        re.compile(r"within 60|before incision|timing|protocol", re.I),
        35,
    ),
    (
        re.compile(r"mitigation.*adaptation|adaptation.*mitigation", re.I),
        re.compile(r"equally", re.I),
        70,
    ),
    (
        re.compile(r"sustainability|climate change|carbon|renewable|reduce waste", re.I),
        re.compile(r"reduce|reuse|recycle|conserve|efficien|renewable|commit", re.I),
        25,
    ),
]

_BAD_OPTION = re.compile(
    r"any hospital staff|another patient|patient only$|^never$|always skip|ignore",
    re.I,
)
_STRONG_OPTION = re.compile(
    r"next of kin|legally authorized|informed consent|correct site|correct patient|"
    r"two identifiers|time out|hand hygiene|WHO|checklist|surrogate",
    re.I,
)


def parse_quiz_screen(text: str) -> tuple[str, list[str]] | None:
    """Read a Storyline 'Let's Review' / multiple-choice screen from plain page text."""
    if not text:
        return None
    lower = text.lower()
    if re.search(
        r"that(?:'s| is) (?:right|incorrect)|correct response|selected the correct|please try again",
        lower,
    ):
        return None
    # The left menu always says "Multiple Choice Question". A real question
    # screen also has a question mark and a Submit button.
    has_submit = bool(re.search(r"\bsubmit\b", lower))
    has_progress = bool(re.search(r"question\s*\d+\s*/\s*\d+", lower))
    has_question = "?" in text or "_____" in text or bool(re.search(r"_{3,}", text))
    if not has_submit:
        return None
    if not (has_question or has_progress):
        return None

    question = ""
    review = re.search(r"Let's Review\s*(.+?\?)", text, re.I | re.S)
    if review:
        question = re.sub(r"\s+", " ", review.group(1)).strip()
    if not question and has_progress:
        after = re.search(
            r"question\s*\d+\s*/\s*\d+\s*([\s\S]{10,400}?)(?=\n\s*\d+[\.\)]|\n\s*submit|\n\s*\d+\.\s)",
            text,
            re.I,
        )
        if after:
            question = re.sub(r"\s+", " ", after.group(1)).strip()
    if not question:
        generic = re.search(r"([A-Za-z][^\n?]{15,400}\?)", text, re.S)
        if generic:
            question = re.sub(r"\s+", " ", generic.group(1)).strip()
    if not question:
        blank = re.search(r"([^\n]{12,300}_{3,}[^\n]{3,80})", text)
        if blank:
            question = re.sub(r"\s+", " ", blank.group(1)).strip()

    numbered_lines = re.findall(r"(?m)^\s*\d+[\.\)]\s+(.+)\s*$", text)
    options = [line.strip() for line in numbered_lines if len(line.strip()) > 4]
    if len(options) < 2:
        inline = re.findall(r"\d+\.\s+(.+?)(?=(?:\s+\d+\.\s)|\s+Submit|$)", text.replace("\n", " "), re.I)
        options = [part.strip() for part in inline if len(part.strip()) > 4]
    if len(options) < 2 and has_submit:
        after_q = re.search(r"\?(.*)Submit", text, re.I | re.S)
        blob = after_q.group(1) if after_q else text
        skip = {"question", "let's review", "multiple choice question"}
        options = [
            line.strip()
            for line in blob.splitlines()
            if line.strip() and line.strip().lower() not in skip and 4 < len(line.strip()) < 180
        ]

    if len(options) < 2:
        return None
    return question, options[:8]


READ_SLIDE_JS = r"""
() => {
  function shown(el) {
    const rect = el.getBoundingClientRect();
    if (rect.width < 12 || rect.height < 8) return null;
    if (rect.bottom < 4 || rect.top > window.innerHeight - 4) return null;
    if (rect.right < 4 || rect.left > window.innerWidth - 4) return null;
    let node = el;
    while (node) {
      const style = getComputedStyle(node);
      if (style.visibility === "hidden" || style.display === "none") return null;
      if (parseFloat(style.opacity || "1") < 0.35) return null;
      node = node.parentElement;
    }
    return rect;
  }

  const blocks = [];
  for (const el of document.querySelectorAll("button, [role='button'], label, p, li, div, span, a, input")) {
    const rect = shown(el);
    if (!rect || rect.left < window.innerWidth * 0.27) continue;
    const text = (el.innerText || el.value || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim();
    if (!text || text.length > 240) continue;
    const childText = Array.from(el.children)
      .map((child) => (child.innerText || "").replace(/\s+/g, " ").trim())
      .filter(Boolean)
      .join(" ");
    if (childText && childText === text) continue;
    blocks.push({ text, top: rect.top, height: rect.height });
  }
  blocks.sort((a, b) => a.top - b.top || a.height - b.height);
  const unique = [];
  for (const block of blocks) {
    const same = unique.find(
      (item) => item.text.toLowerCase() === block.text.toLowerCase() && Math.abs(item.top - block.top) < 12
    );
    if (same) {
      if (block.height < same.height) Object.assign(same, block);
      continue;
    }
    unique.push(block);
  }
  const visibleText = unique.map((block) => block.text).join("\n");
  const submit = unique.find((block) => /^submit$/i.test(block.text));
  const progress = unique.find((block) => /question\s*\d+\s*\/\s*\d+/i.test(block.text));
  let questionBlock = unique.find(
    (block) => block.text.includes("?") || /_{3,}/.test(block.text)
  );
  if (!questionBlock && progress && submit) {
    const anchorTop = progress.top;
    questionBlock = unique.find(
      (block) =>
        block.top > anchorTop + 1 &&
        block.top < submit.top - 8 &&
        block.text.length > 12 &&
        !/^submit$/i.test(block.text) &&
        !/^question\s*\d/i.test(block.text) &&
        !/^\d+[\.\)]\s/.test(block.text)
    );
  }
  const anchor = questionBlock || progress;
  let options = [];
  if (submit && anchor) {
    const stripNum = (text) => text.replace(/^\d+[\.\)]\s*/, "").trim();
    options = unique
      .filter((block) => {
        if (block.top <= anchor.top + 1 || block.top >= submit.top - 2) return false;
        const t = stripNum(block.text);
        if (t.length < 2 || t.length > 120) return false;
        if (/^submit$|^question\s*\d|^exit activity$/i.test(t)) return false;
        return true;
      })
      .map((block) => stripNum(block.text));
    const seen = new Set();
    options = options.filter((t) => {
      const key = t.toLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }
  const feedback = /incorrect|incorrectly selected|the correct answer|that(?:'s| is) not quite right|please try again|that is incorrect/i.test(
    visibleText
  );
  let hasLiveQuestion = Boolean(submit && anchor && options.length >= 2);
  if (feedback) {
    hasLiveQuestion = false;
  }
  const incorrect = feedback || /that is incorrect|please try again/i.test(visibleText);
  const correct =
    !hasLiveQuestion && /that(?:'s| is) right|selected the correct response/i.test(visibleText);
  let kind = "other";
  if (hasLiveQuestion) kind = "quiz";
  else if (incorrect || correct) kind = "result";
  return {
    kind,
    question: questionBlock ? questionBlock.text : "",
    options: options.slice(0, 8),
    incorrect
  };
}
"""


_FEEDBACK_OPTION = re.compile(
    r"incorrectly selected|^incorrect$|not quite right|try again|correct response|that's not|the correct answer",
    re.I,
)


def filter_quiz_options(options: list[str]) -> list[str]:
    cleaned: list[str] = []
    for option in options:
        text = (option or "").strip()
        if len(text) < 2:
            continue
        if _FEEDBACK_OPTION.search(text):
            continue
        cleaned.append(text)
    return cleaned


def merge_wrapped_options(options: list[str]) -> list[str]:
    """Join a wrapped last word, such as a choice split after 'different'."""
    merged: list[str] = []
    for option in options:
        words = option.split()
        if merged and len(words) <= 2 and not option.endswith("?"):
            merged[-1] = f"{merged[-1]} {option}"
        else:
            merged.append(option)
    return merged


FIND_RADIO_JS = r"""
(needle) => {
  const body = (document.body.innerText || "").toLowerCase();
  if (body.includes("invalid answer") || body.includes("complete the question before")) {
    const ok = Array.from(document.querySelectorAll("button, [role='button'], div, span")).find((el) => {
      const label = (el.innerText || "").replace(/\s+/g, " ").trim();
      const rect = el.getBoundingClientRect();
      return /^ok$/i.test(label) && rect.width > 16 && rect.height > 12;
    });
    if (ok) ok.click();
    return { dismissed: true };
  }
  const want = String(needle || "").replace(/\s+/g, " ").trim().toLowerCase();
  if (want.length < 2) return null;
  let best = null;
  let bestArea = Infinity;
  for (const el of document.querySelectorAll("label, p, span, div, li")) {
    const raw = (el.innerText || "").replace(/\s+/g, " ").trim();
    if (!raw) continue;
    const lower = raw.toLowerCase();
    if (!(lower === want || (lower.includes(want) && lower.length < want.length + 24))) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 10 || rect.height > 140) continue;
    if (rect.left < window.innerWidth * 0.28) continue;
    const area = rect.width * rect.height;
    if (area < bestArea) {
      best = rect;
      bestArea = area;
    }
  }
  if (!best) return null;
  return {
    dismissed: false,
    radioX: Math.max(8, best.left - 22),
    radioY: best.top + best.height / 2,
    textX: best.left + Math.min(best.width / 2, 80),
    textY: best.top + best.height / 2
  };
}
"""


def pick_best_option(
    question: str,
    options: list[str],
    materials: Iterable[str] | None = None,
    exclude: Iterable[str] | None = None,
) -> int:
    if not options:
        return 0
    question_l = question.lower()
    materials_list = [{"activity_name": "course", "excerpt": chunk} for chunk in (materials or []) if chunk]
    passages = " ".join(chunk for _, chunk in relevant_passages(question, materials_list, limit=4))
    rejected = [item.lower().strip() for item in (exclude or []) if item and len(item.strip()) > 8]

    best_index = 0
    best_score = -10_000
    for index, option in enumerate(options):
        score = _score_option(question_l, option, passages)
        option_l = option.lower()
        if any(item in option_l or option_l in item for item in rejected):
            score -= 200
        if score > best_score:
            best_score = score
            best_index = index
    return best_index


def _score_option(question_l: str, option: str, passages: str) -> int:
    option_l = option.lower()
    score = 0
    q_words = {w for w in re.findall(r"[a-z]{4,}", question_l)}
    o_words = {w for w in re.findall(r"[a-z]{4,}", option_l)}
    score += len(q_words & o_words) * 3

    if passages:
        p_words = {w for w in re.findall(r"[a-z]{4,}", passages.lower())}
        score += len(o_words & p_words) * 2

    for q_pat, o_pat, boost in _TOPIC_RULES:
        if q_pat.search(question_l) and o_pat.search(option_l):
            score += boost

    if _STRONG_OPTION.search(option_l):
        score += 12
    if _BAD_OPTION.search(option_l):
        score -= 50
    if "climate change" in question_l or question_l.strip().startswith("climate change"):
        if re.search(r"long[- ]term|average.{0,12}climate", option_l):
            score += 55
        if re.search(r"weather|short[- ]term|on a certain day", option_l):
            score -= 45
    if re.search(r"\ball of the above\b|\ball the above\b|\bboth of the above\b", option_l):
        score += 35
    if re.search(r"\btrue\b", option_l) and re.search(r"not true|false", question_l):
        if "not true" in option_l or "false" in option_l:
            score += 20

    # Penalise careless options on consent questions.
    if "consent" in question_l or "unconscious" in question_l:
        if re.search(r"staff member|patient only|another patient", option_l):
            score -= 80

    if re.search(r"sign-?out", question_l):
        not_part = bool(re.search(r"\bnot\b", question_l))
        sign_out_item = bool(
            re.search(r"specimen|instrument count|recovery|equipment problem|procedure name|before the patient leaves", option_l)
        )
        earlier_check = bool(
            re.search(r"before (starting )?incision|before induction|site mark|antibiotic|time-?out", option_l)
        )
        if not_part and earlier_check:
            score += 65
        if not_part and sign_out_item:
            score -= 40
        if not not_part and sign_out_item:
            score += 45

    if re.search(r"sign-?in", question_l) and re.search(
        r"before induction|consent|site mark|pulse oximeter|allerg", option_l
    ):
        score += 40

    if re.search(r"second time[- ]?out", question_l):
        if re.search(r"same patient", option_l) and re.search(r"different surgeon", option_l):
            score += 80
        if re.search(r"different patients|only for emergency|without anesthesia|outpatient", option_l):
            score -= 70

    # Site marking is NOT required for the usual exemptions. A question that
    # asks when marking is still required wants the case that is not an exemption.
    if "site mark" in question_l:
        exemption = bool(
            re.search(
                r"premature|tattoo|\bteeth\b|\btooth\b|single organ|midline|"
                r"cardiac cath|non-predetermined|not predetermined|insertion site|"
                r"life-threatening|interventional",
                option_l,
            )
        )
        still_required = bool(
            re.search(r"still required|is required|must be marked|requires site mark", question_l)
        ) and not re.search(r"not required|exemption|exception", question_l)
        is_exemption_q = bool(re.search(r"exemption|not required|exception|does not require", question_l))
        if still_required:
            if exemption:
                score -= 90
            if re.search(
                r"laterality|left or right|right or left|multiple structure|multiple level|"
                r"one side|either side|\bspine\b|\bfinger\b|\btoe\b|side of the body",
                option_l,
            ):
                score += 70
        elif is_exemption_q and exemption:
            score += 60

    # Prefer longer, specific clinical answers over vague ones.
    if len(option_l) > 40:
        score += 4
    if len(option_l) < 12:
        score -= 3

    return score