"""Generates three realistic demo PDFs so the app can be explored without uploading anything."""
from pathlib import Path

DOCS = {
    "Acme_Annual_Report_2025.pdf": ("Acme Corporation — Annual Report 2025", [
        ("Letter to Shareholders",
         ["Fiscal year 2025 was a defining year for Acme Corporation. Total revenue grew 18% year over year to $4.2 billion, driven by strong demand for our cloud analytics platform and the successful launch of Acme Pulse in March 2025.",
          "Operating margin expanded to 21.4%, up from 17.9% in the prior year, as we scaled infrastructure more efficiently. We ended the year with $1.3 billion in cash and no short-term debt. The Board approved a quarterly dividend of $0.42 per share beginning in Q1 2026."]),
        ("Financial Highlights",
         ["Revenue by segment: Cloud Platform contributed $2.6 billion (62% of total), Enterprise Software $1.1 billion (26%), and Professional Services $0.5 billion (12%). Net income reached $712 million, or $3.18 per diluted share.",
          "Research and development spending was $640 million, representing 15.2% of revenue. Free cash flow was $905 million. Capital expenditures totaled $310 million, mainly for data center expansion in Frankfurt and Singapore."]),
        ("Market Outlook and Strategy",
         ["For fiscal 2026 we expect revenue growth of 14% to 16%, with operating margin between 22% and 23%. Our strategy rests on three pillars: expanding AI-assisted analytics, deepening partnerships with system integrators, and entering the healthcare and public-sector verticals.",
          "We plan to hire approximately 1,200 engineers in 2026, with a focus on machine learning and security. We will also open a new regional headquarters in Austin, Texas in September 2026."]),
        ("Risk Factors",
         ["Our business is subject to risks including intense competition from hyperscale cloud providers, foreign exchange volatility, and evolving data-protection regulation such as the EU AI Act. A major security incident could harm our reputation and result in material liability.",
          "Customer concentration remains a consideration: our ten largest customers accounted for 29% of revenue. Supply chain disruptions could delay data center buildouts. Questions can be directed to investors@acme-corp.example."]),
        ("Sustainability and People",
         ["Acme achieved carbon neutrality for Scope 1 and Scope 2 emissions in 2025 and committed to net-zero across the value chain by 2040. Renewable energy powered 92% of our data centers.",
          "Employee headcount reached 14,800 across 31 countries. Voluntary attrition fell to 8.1%, and women represented 38% of new engineering hires. We invested $42 million in learning and development programs."]),
    ]),
    "Remote_Work_and_Leave_Policy.pdf": ("Northwind Employee Handbook — Remote Work & Leave Policy", [
        ("Purpose and Scope",
         ["This policy applies to all full-time and part-time employees of Northwind Ltd. It defines expectations for remote and hybrid work, paid time off, and leave of absence. It takes effect on January 1, 2026 and supersedes all prior versions.",
          "Managers are responsible for applying the policy consistently. Questions should be sent to people-ops@northwind.example."]),
        ("Remote and Hybrid Work",
         ["Employees may work remotely up to three days per week with manager approval. Core collaboration hours are 10:00 to 15:00 local time, during which employees must be reachable. Fully remote arrangements require approval from a VP and an annual review.",
          "The company provides a one-time home office stipend of $750 and a monthly internet allowance of $40. Equipment such as laptops and monitors remains company property and must be returned within 14 days of separation."]),
        ("Paid Time Off",
         ["Full-time employees accrue 20 days of paid time off per year in their first three years, 25 days from years four to seven, and 30 days thereafter. Unused days up to a maximum of 10 may be carried over into the next calendar year.",
          "Requests of more than five consecutive days should be submitted at least 30 days in advance. Employees also receive 11 public holidays and two floating holidays each year."]),
        ("Parental and Family Leave",
         ["Primary caregivers are entitled to 18 weeks of fully paid parental leave, and secondary caregivers to 8 weeks. Leave may be taken in one block or split into two blocks within 12 months of the birth or adoption.",
          "Employees may also take up to 10 days of paid caregiver leave per year to care for a sick family member. Bereavement leave is 5 days for immediate family and 2 days for extended family."]),
        ("Sick Leave and Wellbeing",
         ["Employees receive 10 paid sick days annually. A medical certificate is required for absences longer than three consecutive days. Mental-health days are treated as sick leave and do not require a certificate.",
          "The Employee Assistance Program offers up to eight free confidential counseling sessions per year for employees and their dependents."]),
    ]),
    "Remote_Work_and_Leave_Policy_v2.pdf": ("Northwind Employee Handbook — Remote Work & Leave Policy (Revised)", [
        ("Purpose and Scope",
         ["This policy applies to all full-time and part-time employees of Northwind Ltd. It defines expectations for remote and hybrid work, paid time off, and leave of absence. It takes effect on July 1, 2026 and supersedes all prior versions.",
          "Managers are responsible for applying the policy consistently. Questions should be sent to people-ops@northwind.example."]),
        ("Remote and Hybrid Work",
         ["Employees may work remotely up to two days per week with manager approval. Core collaboration hours are 10:00 to 16:00 local time, during which employees must be reachable. Fully remote arrangements require approval from a VP and a semi-annual review.",
          "The company provides a one-time home office stipend of $900 and a monthly internet allowance of $40. Equipment such as laptops and monitors remains company property and must be returned within 7 days of separation."]),
        ("Paid Time Off",
         ["Full-time employees accrue 22 days of paid time off per year in their first three years, 26 days from years four to seven, and 30 days thereafter. Unused days up to a maximum of 5 may be carried over into the next calendar year.",
          "Requests of more than five consecutive days should be submitted at least 30 days in advance. Employees also receive 11 public holidays and two floating holidays each year."]),
        ("Parental and Family Leave",
         ["Primary caregivers are entitled to 20 weeks of fully paid parental leave, and secondary caregivers to 10 weeks. Leave may be taken in one block or split into three blocks within 12 months of the birth or adoption.",
          "Employees may also take up to 10 days of paid caregiver leave per year to care for a sick family member. Bereavement leave is 5 days for immediate family and 2 days for extended family."]),
        ("Sick Leave and Wellbeing",
         ["Employees receive 10 paid sick days annually. A medical certificate is required for absences longer than three consecutive days. Mental-health days are treated as sick leave and do not require a certificate.",
          "The Employee Assistance Program offers up to twelve free confidential counseling sessions per year for employees and their dependents."]),
        ("Learning Budget",
         ["Each employee receives an annual learning budget of $1,200 for courses, books and conferences. Unused budget does not roll over. Requests must be approved by a manager before purchase."]),
    ]),
    "RAG_Primer.pdf": ("Retrieval-Augmented Generation: A Practical Primer", [
        ("What is RAG?",
         ["Retrieval-Augmented Generation (RAG) combines a retrieval system with a generative language model. Instead of relying only on knowledge stored in model weights, a RAG system retrieves relevant passages from an external corpus at query time and supplies them to the model as context.",
          "This grounds answers in verifiable sources, reduces hallucination, and lets organizations keep knowledge up to date without retraining the model."]),
        ("Chunking Strategies",
         ["Documents are split into chunks before indexing. Fixed-size chunking is simple but can cut sentences in half. Sentence-aware chunking with a small overlap preserves meaning at boundaries. Typical chunk sizes range from 200 to 1,000 tokens.",
          "Preserving metadata such as page number and section heading is essential for citations. Smaller chunks improve precision, while larger chunks provide more context to the generator."]),
        ("Hybrid Search and Reranking",
         ["Lexical methods such as BM25 excel at exact keyword matches, names and identifiers. Dense embeddings capture semantic similarity and paraphrases. Hybrid search combines both signals, often with Reciprocal Rank Fusion, which merges ranked lists without needing comparable scores.",
          "A cross-encoder reranker can then rescore the top candidates for higher precision. Retrieval quality is commonly measured with recall at k, mean reciprocal rank and nDCG."]),
        ("Evaluation and Failure Modes",
         ["Common failure modes include retrieving irrelevant passages, losing context across chunk boundaries, and the model ignoring the supplied context. Faithfulness and answer relevance are evaluated separately from retrieval quality.",
          "Mitigations include query rewriting, metadata filters, citation requirements in the prompt, and abstaining when the retrieved evidence is weak. Scanned PDFs require OCR before they can be indexed."]),
    ]),
}


def make_samples(out_dir: Path) -> list[Path]:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    out_dir.mkdir(parents=True, exist_ok=True)
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=11, leading=16, spaceAfter=8)
    paths = []
    for fname, (title, sections) in DOCS.items():
        path = out_dir / fname
        doc = SimpleDocTemplate(str(path), pagesize=A4, title=title, author="DocIntel Samples",
                                leftMargin=22 * mm, rightMargin=22 * mm, topMargin=22 * mm, bottomMargin=20 * mm)
        flow = [Paragraph(title, ss["Title"]), Spacer(1, 10)]
        for i, (head, paras) in enumerate(sections):
            if i and i % 2 == 0:
                flow.append(PageBreak())
            flow.append(Paragraph(head, ss["Heading2"]))
            flow.extend(Paragraph(p, body) for p in paras)
        doc.build(flow)
        paths.append(path)
    return paths
