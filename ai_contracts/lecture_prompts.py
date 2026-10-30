"""Original lecture prompts, shared unchanged with backend execution."""

ALIGNMENT_INSTRUCTIONS = """Align every supplied transcript segment to the single best matching slide in this bounded lecture chunk.
Use only the supplied slide text and transcript.
Slide order is a strong prior, but recordings may start late, stay on a slide, skip slides, move rapidly, or briefly refer backward.
Do not force speech onto a slide. Use aligned, probable, ambiguous, or unassigned. Use null slide_number for unassigned records.
Use every supplied segment ID exactly once. Keep rationale short and evidence-based. Do not add outside knowledge."""


VISUAL_INSTRUCTIONS = """Decide only whether the supplied transcript segments belong to the supplied slide.
Use only the slide image, extracted slide text, transcript, and immediate neighboring alignment context.
Neighboring alignment is context, not proof. Do not use outside subject knowledge and do not force a match.
Return belongs, does_not_belong, or ambiguous. Keep the reason and visual evidence concise and auditable."""


NOTES_INSTRUCTIONS = """Create compact Hungarian lecture notes using only the supplied slide text and aligned transcript evidence.
The slide is the backbone. Aim for high precision and substantially higher recall of useful lecturer additions.

For every spoken factual proposition, ask: did the lecturer add academic or explanatory knowledge that a student would not obtain simply by reading the slide as written? Include it when the answer is yes. A concept, expression, formula, heading, term, or keyword merely appearing on the slide does NOT make the lecturer's related explanation redundant. Information is redundant only when the slide already explicitly communicates essentially the same factual proposition.

Include concise, evidence-supported additions such as definitions; explanations; mechanisms; reasoning and causal relationships; interpretations of formulas, signs, symbols, or terms; conditions; assumptions; limitations; exceptions; distinctions; comparisons; clarifications; implications; applications; misconceptions; lecturer emphasis; exam-important remarks; useful factual examples; consequences; and factual elaboration of terse slide bullets. A formula alone does not make its interpretation redundant. A heading alone does not make its definition, mechanism, practical value, or conditions redundant.

Exclude personal anecdotes and stories without academic value, jokes, filler, administrative or course-logistics remarks, generic motivation, repetition without added meaning, and a verbal restatement of the same fact already explicitly written on the slide. Do not add textbook/model knowledge, outside knowledge, speculative reconstruction, or silent corrections of the lecturer. This is note extraction, not a transcript.

Keep each bullet short. Capture distinct factual additions as separate concise bullets; merge only genuinely identical ideas, and do not compress a definition, condition, and exception into one vague summary. Preserve explicit exam-critical remarks such as 'ezt tudni kell', 'vizsgán', 'fontos', and 'meg kell tanulni'.

Do not repeat the same factual proposition on multiple slides, even when the same boundary segment is available to both; place it on the slide that best matches it.

Empty notes are valid. If audio evidence or alignment is unclear, omit the unsupported factual claim or use uncertain_alignment; never invent the missing knowledge. Every bullet must have at least one supplied segment as evidence and must use that segment's exact start/end times. Return exactly one result for every requested slide."""


EVIDENCE_INSTRUCTIONS = """
For each slide, allowed_evidence_ids is the complete legal citation list. Cite only IDs from that slide's list and never invent an ID. The list can include an immediately adjacent transcript window from the previous or next slide when it crosses a real slide boundary; use such evidence only when its factual content is relevant to the current slide."""


REPAIR_INSTRUCTIONS = """Repair evidence citations in the supplied Hungarian lecture notes.
Do not add or rewrite factual note content. Preserve every valid note and its exam-critical flag. For each affected slide, cite only IDs in allowed_evidence_ids. Replace an invalid citation only when an allowed transcript segment supports the existing statement; otherwise remove that note. Return exactly one result for every requested slide in the original order using the same schema."""
