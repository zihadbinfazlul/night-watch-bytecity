import pypdf, os, sys
files = {
 "problem": r"d:\NIGHT WATCH\docs\extracted\problem_set\Night_Watch_Problem_Statement.pdf",
 "rule_lang": r"d:\NIGHT WATCH\docs\extracted\problem_set\Night_Watch_Rule_Language.pdf",
 "rulebook": r"C:\Users\hp\Downloads\Byte-City-Rulebook.pdf",
}
os.makedirs(r"d:\NIGHT WATCH\docs\text", exist_ok=True)
for k, p in files.items():
    try:
        r = pypdf.PdfReader(p)
        txt = []
        for i, pg in enumerate(r.pages):
            txt.append(f"\n===== PAGE {i+1} =====\n" + (pg.extract_text() or ""))
        out = rf"d:\NIGHT WATCH\docs\text\{k}.txt"
        open(out, "w", encoding="utf-8").write("\n".join(txt))
        print(k, "pages:", len(r.pages), "chars:", sum(len(t) for t in txt))
    except Exception as e:
        print(k, "ERR", type(e).__name__, e)
