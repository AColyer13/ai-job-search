"""The per-job resume (2026-12-10): only the order of projects and skills and the summary may change, and any
failure uploads the base PDF."""
from pathlib import Path
from types import SimpleNamespace

import docx
import pytest

import applied_log
import resume_tailor
from resume_tailor import tailor as real_tailor  # imported before the autouse stub replaces the module attribute

POSTING = {"id": "j1", "title": "Junior Software Engineer", "company": "Acme",
           "description": "We build with Firebase and Firestore. Experience with Tailwind is a plus. SQL helps."}


def make_resume(folder):
    doc = docx.Document()

    def line(bold, rest=""):
        p = doc.add_paragraph()
        p.add_run(bold).bold = True
        if rest:
            p.add_run(rest)
        return p

    doc.add_paragraph().add_run("ADAM COLYER").bold = True
    doc.add_paragraph("Twin Cities, MN · (612) 710-7700 · adamcolyer@gmail.com")
    line("SUMMARY")
    doc.add_paragraph("Full-stack engineer building TypeScript, React, and Python apps. Sold technical products for nearly five years.")
    line("TECHNICAL SKILLS")
    line("Backend & Databases: ", "Node.js, FastAPI, SQL (PostgreSQL), Firebase/Firestore")
    line("Languages: ", "English (Native), Spanish (Beginner)")
    line("PROJECTS")
    line("MissionCtrl", "  —  Satellite mission simulator")
    doc.add_paragraph("Next.js 15 · TypeScript · Three.js")
    doc.add_paragraph("Renders satellites on a 3D globe.", style="List Bullet")
    line("Valley Forge Automotive", "  —  Shop management system")
    doc.add_paragraph("React · TypeScript · Firebase Auth · Firestore · Tailwind CSS")
    doc.add_paragraph("Role checks in Firestore.", style="List Bullet")
    line("EXPERIENCE")
    doc.add_paragraph("Account Executive | Citizen Observer")
    path = folder / "Base.docx"
    doc.save(str(path))
    pdf = folder / "Base.pdf"
    pdf.write_bytes(b"%PDF base")
    return pdf


def fake_export(pages=1, base=1):
    def export(base_docx, src, pdf):
        Path(pdf).write_bytes(b"%PDF tailored")
        return {"base": base, "pages": pages}
    return export


@pytest.fixture(autouse=True)
def no_pdftotext(monkeypatch):
    monkeypatch.setattr(resume_tailor, "pdf_text", lambda pdf: None)


def test_reordering_puts_matching_projects_and_skills_first_and_keeps_every_line(tmp_path):
    base = make_resume(tmp_path)
    pdf, note = real_tailor(dict(POSTING), str(base), out_dir=tmp_path / "out", export=fake_export())
    assert pdf.endswith("Adam_Colyer_Resume.pdf") and "projects: Valley Forge Automotive, MissionCtrl" in note
    doc = docx.Document(str(tmp_path / "out" / "j1" / "Adam_Colyer_Resume.docx"))
    lines = resume_tailor.doc_lines(doc)
    assert lines.index("Valley Forge Automotive  —  Shop management system") < lines.index("MissionCtrl  —  Satellite mission simulator")
    assert "Backend & Databases: SQL (PostgreSQL), Firebase/Firestore, Node.js, FastAPI" in lines
    assert "Languages: English (Native), Spanish (Beginner)" in lines  # spoken languages are left alone
    base_lines = resume_tailor.doc_lines(docx.Document(str(tmp_path / "Base.docx")))
    assert resume_tailor.same_lines(base_lines, lines)


def test_a_tailored_pdf_is_logged_as_its_base_resume_marked_tailored(tmp_path):
    base = make_resume(tmp_path)
    pdf, _ = real_tailor(dict(POSTING), str(base), out_dir=tmp_path / "out", export=fake_export())
    assert applied_log.resume_version(pdf, hash_file=False) == "Base+tailored"
    assert applied_log.resume_version(str(base), hash_file=False) == "Base"


@pytest.mark.parametrize("export,why", [
    (fake_export(pages=2, base=1), "ran to 2 pages"),
    (lambda *a: (_ for _ in ()).throw(RuntimeError("Word did not finish the export")), "Word did not finish"),
])
def test_a_longer_or_failed_export_uploads_the_base(tmp_path, export, why):
    base = make_resume(tmp_path)
    pdf, note = real_tailor(dict(POSTING), str(base), out_dir=tmp_path / "out", export=export)
    assert pdf == str(base) and why in note


def test_no_word_file_or_no_posting_text_uploads_the_base(tmp_path):
    lonely = tmp_path / "Lonely.pdf"
    lonely.write_bytes(b"%PDF")
    assert real_tailor(dict(POSTING), str(lonely), out_dir=tmp_path)[0] == str(lonely)
    base = make_resume(tmp_path)
    assert real_tailor({**POSTING, "description": ""}, str(base), out_dir=tmp_path)[0] == str(base)


def _runner(text):
    return lambda prompt, **kw: SimpleNamespace(ok=True, text=text, provider="grok", attempts=[])


def test_a_summary_that_names_something_the_resume_lacks_is_dropped(monkeypatch):
    resume = "Full-stack engineer building TypeScript, React, and Python apps. Coding Temple. MissionCtrl."
    base = "Full-stack engineer building TypeScript, React, and Python apps."
    job = {"title": "SWE", "company": "Acme", "description": "Kubernetes and Go."}
    assert resume_tailor.write_summary(job, base, _runner("Builds Kubernetes services in Go."), resume) is None
    good = "Builds TypeScript, React, and Python apps."
    assert resume_tailor.write_summary(job, base, _runner(good), resume) == good
    long = " ".join(["TypeScript"] * 40)
    assert resume_tailor.write_summary(job, base, _runner(long), resume) is None


def test_the_agent_uploads_whatever_the_tailor_returns_and_survives_its_failure(monkeypatch):
    import apply_agent
    agent = SimpleNamespace(runner=None)
    monkeypatch.setattr(apply_agent, "setting", lambda name, default="": "1")
    monkeypatch.setattr(resume_tailor, "tailor", lambda job, base, **kw: ("C:/t/Adam_Colyer_Resume.pdf", "projects"))
    job = {}
    assert apply_agent.Agent.tailored_resume(agent, job, "C:/base.pdf", {}) == "C:/t/Adam_Colyer_Resume.pdf"

    def boom(*a, **k):
        raise OSError("disk")
    monkeypatch.setattr(resume_tailor, "tailor", boom)
    assert apply_agent.Agent.tailored_resume(agent, job, "C:/base.pdf", {}) == "C:/base.pdf"
    assert "disk" in job["resume_note"]
    monkeypatch.setattr(apply_agent, "setting", lambda name, default="": "0")
    assert apply_agent.Agent.tailored_resume(agent, {}, "C:/base.pdf", {}) == "C:/base.pdf"
