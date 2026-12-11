"""Words Amanah never uses about an appeal or a person.

One list for the verdict's banned word test and the vetter console, whose entry text reaches
donors.
"""

import re

BANNED_WORDS = re.compile(
    r"\b(scam|scammer|scams|fraud|fraudulent|fake|hoax|liar|stolen|steal|criminal)\b",
    re.IGNORECASE,
)
