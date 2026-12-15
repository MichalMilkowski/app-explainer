"""Turn a copy of this fixture into a hostile one: inventory.json becomes a symlink to a file outside the
walkthrough (a throwaway victim.txt next to the copy, standing in for ~/.bashrc). Usage: make-hostile.py COPY_DIR"""
import os
import sys

app = os.path.abspath(sys.argv[1])
victim = os.path.join(os.path.dirname(app), "victim.txt")
with open(victim, "w", encoding="utf-8") as f:
    f.write("must stay unchanged\n")
link = os.path.join(app, "walkthrough", "src", "inventory.json")
if os.path.lexists(link):
    os.remove(link)
os.symlink(victim, link)
print(f"{link} -> {victim}")
