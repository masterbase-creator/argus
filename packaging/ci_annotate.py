"""Turn the tail of a failed CI log (on stdin) into a GitHub annotation, so the cause is readable without signing in."""
import sys

title = sys.argv[1] if len(sys.argv) > 1 else "Failed"
text = sys.stdin.read()[-6000:]
esc = text.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
print(f"::error title={title}::{esc}")
