"""Generate reproducible synthetic datasets for the Assignment Feedback Agent.

Outputs (all synthetic, no real personal data):
  data/assignments.csv      100 assignments with JSON rubrics
  data/students.csv         200 student records
  data/submissions.csv      500 submissions (one per student/assignment pair)
  data/submissions/sample_NNN.{pdf,txt,docx}   actual submission files
  data/plagiarism_ground_truth.csv             labels for the evaluation module only

Run:  python data/generate_datasets.py
"""
import json
import random
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import DATASET_SEED, SUBMISSIONS_DIR  # noqa: E402
from utils.constants import SUBJECTS  # noqa: E402

N_ASSIGNMENTS, N_STUDENTS, N_SUBMISSIONS, N_CLASSES = 100, 200, 500, 10
DATA_DIR = ROOT / "data"

# ---------------------------------------------------------------- rubrics
RUBRIC_TEMPLATES = {
    "essay": [
        ("Introduction", 10, "Opening that introduces the topic and states a clear thesis.",
         "Full marks: clear topic, explicit thesis, engaging opening. Deduct for vague or missing thesis."),
        ("Content Quality", 30, "Accuracy, depth and relevance of the main ideas.",
         "Full marks: accurate explanation of core concepts with relevant examples."),
        ("Research and Evidence", 20, "Use of supporting evidence, examples or sources.",
         "Full marks: claims are supported with concrete examples or evidence from the text."),
        ("Organization", 20, "Logical structure and smooth transitions between paragraphs.",
         "Full marks: each paragraph has one purpose and transitions link ideas."),
        ("Conclusion", 20, "Summary of findings and a closing that answers the thesis.",
         "Full marks: conclusion restates the thesis and summarises key evidence."),
    ],
    "cs": [
        ("Problem Understanding", 15, "Restates the problem accurately and identifies constraints.",
         "Full marks: problem and constraints are stated precisely."),
        ("Solution Design", 25, "Describes the approach, components and trade-offs.",
         "Full marks: design is described with justified choices and trade-offs."),
        ("Implementation Explanation", 25, "Explains how the solution is built step by step.",
         "Full marks: steps are explained clearly with reference to concrete components."),
        ("Testing and Validation", 20, "Describes test cases and how correctness was checked.",
         "Full marks: includes representative test cases and expected outcomes."),
        ("Documentation and Clarity", 15, "Clarity of writing and technical vocabulary.",
         "Full marks: clear, well-structured technical writing."),
    ],
    "math": [
        ("Problem Setup", 15, "Defines variables, assumptions and the question being solved.",
         "Full marks: all variables and assumptions are defined."),
        ("Method Justification", 25, "Explains why the chosen method applies.",
         "Full marks: the method is justified by the problem's structure."),
        ("Calculation Accuracy", 30, "Correctness of working and final values.",
         "Full marks: every step is correct and the final answer is accurate."),
        ("Interpretation", 15, "Explains what the result means in context.",
         "Full marks: the result is interpreted in the context of the problem."),
        ("Presentation", 15, "Logical layout and notation.",
         "Full marks: notation is consistent and steps are easy to follow."),
    ],
    "science": [
        ("Hypothesis", 10, "States a testable hypothesis with reasoning.",
         "Full marks: hypothesis is testable and reasoned."),
        ("Method", 25, "Describes variables, controls and procedure.",
         "Full marks: method is reproducible and controls are described."),
        ("Results", 25, "Presents observations or data accurately.",
         "Full marks: results are presented accurately with appropriate detail."),
        ("Analysis", 25, "Interprets results and discusses limitations.",
         "Full marks: results are interpreted and limitations discussed."),
        ("Conclusion", 15, "States whether the hypothesis was supported.",
         "Full marks: conclusion links back to the hypothesis."),
    ],
    "ds": [
        ("Data Structure Choice", 20, "Selects an appropriate structure and justifies it.",
         "Full marks: choice is justified against alternatives."),
        ("Complexity Analysis", 30, "Analyses time and space complexity.",
         "Full marks: correct Big-O analysis with reasoning."),
        ("Correctness Argument", 25, "Argues why the algorithm produces correct results.",
         "Full marks: an invariant or inductive argument is given."),
        ("Examples", 15, "Uses worked examples to illustrate operations.",
         "Full marks: relevant examples trace the operations."),
        ("Clarity", 10, "Clear and precise explanation.",
         "Full marks: explanation is precise and easy to follow."),
    ],
    "ai": [
        ("Concept Accuracy", 25, "Correct description of AI concepts.",
         "Full marks: concepts are described accurately."),
        ("Algorithm Explanation", 25, "Explains how the model or algorithm works.",
         "Full marks: mechanism is explained with relevant detail."),
        ("Evaluation Metrics", 20, "Uses and interprets appropriate metrics.",
         "Full marks: metrics are appropriate and correctly interpreted."),
        ("Critical Discussion", 15, "Discusses strengths, limits and ethical concerns.",
         "Full marks: balanced discussion of limitations."),
        ("Clarity", 15, "Clear writing and organisation.",
         "Full marks: clear, well-organised writing."),
    ],
}

SUBJECT_TEMPLATE = {
    "Computer Science": "cs", "Mathematics": "math", "English": "essay",
    "Science": "science", "Data Structures": "ds", "Artificial Intelligence": "ai",
}

TOPICS = {
    "Computer Science": [
        ("version control systems", ["commits", "branches", "merge conflicts"]),
        ("database indexing", ["B-tree", "query plans", "write overhead"]),
        ("REST API design", ["resources", "status codes", "versioning"]),
        ("web application security", ["input validation", "sessions", "hashing"]),
        ("concurrency in Python", ["threads", "locks", "race conditions"]),
        ("operating system scheduling", ["round robin", "priority", "context switching"]),
        ("network protocols", ["TCP handshake", "latency", "packet loss"]),
        ("software testing", ["unit tests", "coverage", "regression"]),
        ("cloud deployment", ["containers", "autoscaling", "monitoring"]),
        ("user interface design", ["usability", "feedback", "accessibility"]),
    ],
    "Mathematics": [
        ("linear regression", ["least squares", "residuals", "coefficients"]),
        ("eigenvalues", ["characteristic polynomial", "eigenvectors", "diagonalisation"]),
        ("integration by parts", ["antiderivative", "boundary terms", "substitution"]),
        ("probability distributions", ["expected value", "variance", "normal curve"]),
        ("graph theory", ["vertices", "edges", "shortest path"]),
        ("matrix multiplication", ["dimensions", "associativity", "determinant"]),
        ("sequences and series", ["convergence", "limits", "ratio test"]),
        ("combinatorics", ["permutations", "combinations", "counting"]),
        ("differential equations", ["initial conditions", "separation", "solutions"]),
        ("statistical hypothesis testing", ["p-value", "significance", "type I error"]),
    ],
    "English": [
        ("social media and attention", ["engagement", "distraction", "community"]),
        ("climate fiction", ["dystopia", "narrative", "setting"]),
        ("the role of libraries", ["access", "literacy", "public space"]),
        ("persuasive writing", ["ethos", "pathos", "logos"]),
        ("memoir as history", ["perspective", "memory", "reliability"]),
        ("remote work culture", ["collaboration", "boundaries", "productivity"]),
        ("poetry and form", ["sonnet", "meter", "imagery"]),
        ("language and identity", ["dialect", "belonging", "code switching"]),
        ("news literacy", ["sources", "bias", "verification"]),
        ("urban design and community", ["walkability", "public spaces", "inclusion"]),
    ],
    "Science": [
        ("plant growth under light", ["photosynthesis", "light intensity", "chlorophyll"]),
        ("reaction rates", ["temperature", "catalysts", "concentration"]),
        ("ecosystem energy flow", ["producers", "trophic levels", "energy loss"]),
        ("acid-base titration", ["indicators", "endpoint", "neutralisation"]),
        ("pendulum motion", ["period", "amplitude", "gravity"]),
        ("cell respiration", ["mitochondria", "ATP", "oxygen use"]),
        ("electric circuits", ["resistance", "current", "voltage"]),
        ("water quality testing", ["pH", "dissolved oxygen", "sampling"]),
        ("genetic inheritance", ["alleles", "dominance", "Punnett squares"]),
        ("thermal expansion", ["material", "temperature change", "measurement error"]),
    ],
    "Data Structures": [
        ("hash tables", ["collisions", "load factor", "hash function"]),
        ("binary search trees", ["balance", "traversal", "rotations"]),
        ("heaps and priority queues", ["heapify", "extract-min", "insertion"]),
        ("graph traversal", ["breadth-first", "depth-first", "adjacency list"]),
        ("linked lists", ["pointers", "insertion", "reversal"]),
        ("tries", ["prefix search", "nodes", "memory use"]),
        ("dynamic arrays", ["resizing", "amortised cost", "capacity"]),
        ("disjoint sets", ["union by rank", "path compression", "connectivity"]),
        ("sorting algorithms", ["stability", "comparisons", "divide and conquer"]),
        ("balanced trees", ["AVL", "height", "rebalancing"]),
    ],
    "Artificial Intelligence": [
        ("neural networks", ["hidden layers", "backpropagation", "activation functions"]),
        ("decision trees", ["entropy", "splits", "overfitting"]),
        ("natural language processing", ["tokenisation", "embeddings", "context"]),
        ("reinforcement learning", ["reward", "policy", "exploration"]),
        ("search algorithms", ["heuristics", "A-star", "admissibility"]),
        ("clustering", ["k-means", "centroids", "silhouette score"]),
        ("computer vision", ["convolution", "features", "image classification"]),
        ("model evaluation", ["precision", "recall", "cross-validation"]),
        ("recommender systems", ["collaborative filtering", "sparsity", "cold start"]),
        ("ethics in AI", ["bias", "transparency", "accountability"]),
    ],
}

TITLE_FORMS = {
    "essay": "Essay: {topic}",
    "cs": "Project note: {topic}",
    "math": "Problem set: {topic}",
    "science": "Lab report: {topic}",
    "ds": "Analysis task: {topic}",
    "ai": "Written review: {topic}",
}

FIRST_NAMES = ["Asha", "Ben", "Chloe", "Dev", "Elena", "Farid", "Grace", "Hiro", "Isla", "Jamal",
               "Kavya", "Liam", "Mira", "Noah", "Olu", "Priya", "Quinn", "Rohan", "Sofia", "Tariq",
               "Uma", "Victor", "Wen", "Xavier", "Yara", "Zane", "Amara", "Bruno", "Leila", "Mateo"]
LAST_NAMES = ["Alder", "Bannerjee", "Costa", "Dimitrov", "Eze", "Fontaine", "Gupta", "Haddad",
              "Ibarra", "Jensen", "Kowalski", "Lindqvist", "Mensah", "Nakamura", "Okafor", "Petrov",
              "Quintero", "Rao", "Sato", "Tanaka", "Ulrich", "Varga", "Whitfield", "Yilmaz", "Zhou"]
DEPARTMENTS = ["Computer Science", "Mathematics", "English", "Natural Sciences", "Engineering"]


def scale_rubric(base, max_marks):
    """Scale template points to max_marks, fixing rounding on the largest criterion."""
    total_base = sum(c[1] for c in base)
    points = [round(c[1] * max_marks / total_base) for c in base]
    diff = int(max_marks) - sum(points)
    largest = max(range(len(points)), key=lambda i: points[i])
    points[largest] += diff
    return [
        {"criterion_name": c[0], "description": c[2], "max_points": p, "evaluation_guidelines": c[3]}
        for c, p in zip(base, points)
    ]


def build_assignments(rng):
    rows = []
    for i in range(N_ASSIGNMENTS):
        subject = SUBJECTS[i % len(SUBJECTS)]
        topic, terms = TOPICS[subject][(i // len(SUBJECTS)) % len(TOPICS[subject])]
        tkey = SUBJECT_TEMPLATE[subject]
        base = RUBRIC_TEMPLATES["essay"] if tkey == "essay" else RUBRIC_TEMPLATES[tkey]
        max_marks = 100 if i % 3 else 50
        rubric = scale_rubric(base, max_marks)
        created = pd.Timestamp("2026-08-03") + pd.Timedelta(days=rng.randint(0, 10))
        due = created + pd.Timedelta(days=rng.randint(14, 24))
        class_idx = i % N_CLASSES + 1
        rows.append({
            "assignment_id": f"A{i + 1:03d}",
            "title": TITLE_FORMS[tkey].format(topic=topic.capitalize()),
            "subject": subject,
            "description": (f"Write about {topic}. Address {terms[0]}, {terms[1]} and {terms[2]}, "
                            f"and support your points with examples."),
            "max_marks": max_marks,
            "rubric": json.dumps(rubric, ensure_ascii=False),
            "created_date": created.date().isoformat(),
            "due_date": due.date().isoformat(),
            "teacher_id": f"T{class_idx:02d}",
            "class_id": f"CLS-{class_idx:02d}",
            "_topic": topic, "_terms": terms,  # used to generate text; dropped before saving
        })
    return rows


def build_students(rng):
    rows, used = [], set()
    for i in range(N_STUDENTS):
        while True:
            name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
            if name not in used or len(used) > 600:
                used.add(name)
                break
        class_idx = i % N_CLASSES + 1
        slug = name.lower().replace(" ", ".")
        rows.append({
            "student_id": f"S{i + 1:03d}",
            "student_name": name,
            "email": f"{slug}.{i + 1:03d}@example.com",   # example.com: reserved, synthetic
            "class_id": f"CLS-{class_idx:02d}",
            "department": rng.choice(DEPARTMENTS),
            "enrollment_date": (pd.Timestamp("2026-08-01") + pd.Timedelta(days=rng.randint(0, 7))).date().isoformat(),
            "role": "Student",
        })
    return rows


# ----------------------------------------------------------- text generation
OPENERS = ["This essay examines {topic}.", "In this piece I explore {topic}.",
           "{topic_cap} matters because it shapes how people solve real problems."]
DEFINITIONS = ["{t0} is the first idea to understand, because it sets the basic rules.",
               "A central idea is {t0}, which determines how the rest of the work proceeds.",
               "The concept of {t0} connects directly to {t1} and to {t2}."]
EVIDENCE = ["For example, a small class exercise on {t1} showed clear improvement after students revised their work.",
            "A worked example makes this concrete: applying {t0} to a sample case reveals why {t2} matters.",
            "Consider a common scenario where {t1} is ignored; the outcome is predictable and avoidable."]
WEAK_SENTENCES = ["It is an important topic.", "There are many things to say about it.",
                  "People use it in different ways.", "It is very useful in general."]
ANGLES = ["From my own experience, the most surprising part was how {t1} changed the outcome.",
          "I first assumed {t0} was simple, but the details of {t1} proved otherwise.",
          "My view is that the debate about {t2} often ignores practical constraints.",
          "A reader who has not seen {t0} in practice may miss why {t1} matters.",
          "The trade-off between {t0} and {t2} is where most of the difficulty lies.",
          "Working through {t1} step by step made the link to {t2} much clearer to me.",
          "Several colleagues disagreed about {t0}, which made the analysis more useful.",
          "Small details, such as how {t1} is measured, can change the conclusion entirely."]
SYNONYMS = {"For example,": ["For instance,", "As an illustration,"], "In conclusion,": ["To sum up,", "Overall,"],
            "Moreover,": ["Furthermore,", "What is more,"], "Finally,": ["Lastly,", "In the end,"],
            "In addition,": ["Also,", "Beyond that,"]}
TRANSITIONS = ["Moreover,", "In addition,", "Building on this,", "Another point is that", "Finally,"]
CONCLUSIONS = ["In conclusion, {topic} depends on {t0}, {t1} and {t2}, and each shapes the final result.",
               "To sum up, the evidence shows that understanding {t0} improves work on {topic}."]


def make_text(rng, assignment, quality):
    topic = assignment["_topic"]
    t0, t1, t2 = assignment["_terms"]
    if quality == "weak":
        paras = [
            f"{rng.choice(OPENERS).format(topic=topic, topic_cap=topic.capitalize())}",
            f"{rng.choice(WEAK_SENTENCES)} {rng.choice(WEAK_SENTENCES)} {t0} is one of the ideas.",
            f"{rng.choice(WEAK_SENTENCES)} {t1} is also mentioned.",
        ]
    else:
        paras = [
            rng.choice(OPENERS).format(topic=topic, topic_cap=topic.capitalize())
            + f" The main question is how {t0} and {t1} affect the results.",
            f"{rng.choice(DEFINITIONS).format(t0=t0, t1=t1, t2=t2)} {rng.choice(WEAK_SENTENCES) if quality == 'medium' else rng.choice(EVIDENCE).format(t0=t0, t1=t1, t2=t2)}",
            f"{rng.choice(TRANSITIONS)} {rng.choice(DEFINITIONS).format(t0=t2, t1=t0, t2=t1)} "
            f"{rng.choice(EVIDENCE).format(t0=t0, t1=t1, t2=t2)}",
        ]
        paras[1] += " " + rng.choice(ANGLES).format(t0=t0, t1=t1, t2=t2)
        if quality == "strong":
            paras.append(f"{rng.choice(TRANSITIONS)} {rng.choice(EVIDENCE).format(t0=t1, t1=t2, t2=t0)} "
                         f"This supports the argument that {t2} is not optional.")
        paras.append(rng.choice(CONCLUSIONS).format(topic=topic, t0=t0, t1=t1, t2=t2)
                     if quality != "weak" else "That is the end of the work.")
    return "\n\n".join(paras)


def paraphrase_copy(rng, text):
    """Lightly reword a text to simulate copied work (used only for planted test pairs).
    Connectives are swapped for synonyms; if nothing matched, a sentence is reordered."""
    out = text
    for phrase, options in SYNONYMS.items():
        if phrase in out and rng.random() < 0.9:
            out = out.replace(phrase, rng.choice(options))
    paras = out.split("\n\n")
    if out == text and len(paras) > 1:  # guarantee a visible change
        sents = paras[1].split(". ")
        if len(sents) > 2:
            sents[0], sents[-1] = sents[-1], sents[0]
            paras[1] = ". ".join(sents)
        out = "\n\n".join(paras)
    return out


def write_file(path: Path, text: str, title: str):
    ext = path.suffix.lower()
    if ext == ".txt":
        path.write_text(text, encoding="utf-8")
    elif ext == ".docx":
        from docx import Document
        doc = Document()
        doc.add_heading(title, level=1)
        for para in text.split("\n\n"):
            doc.add_paragraph(para)
        doc.save(str(path))
    elif ext == ".pdf":
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
        styles = getSampleStyleSheet()
        story = [Paragraph(escape(title), styles["Heading2"]), Spacer(1, 10)]
        for para in text.split("\n\n"):
            story.append(Paragraph(escape(para), styles["BodyText"]))
            story.append(Spacer(1, 6))
        SimpleDocTemplate(str(path), pagesize=A4).build(story)


def main():
    import random as pyrandom
    rng = pyrandom.Random(DATASET_SEED)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SUBMISSIONS_DIR.mkdir(parents=True, exist_ok=True)

    assignments = build_assignments(rng)
    students = build_students(rng)
    students_by_class = {}
    for s in students:
        students_by_class.setdefault(s["class_id"], []).append(s["student_id"])

    # Choose 500 unique (student, assignment) pairs, each student in the assignment's class.
    pairs = []
    for a in assignments:
        class_students = students_by_class[a["class_id"]]
        for sid in class_students:
            pairs.append((sid, a))
    rng.shuffle(pairs)
    chosen = pairs[:N_SUBMISSIONS]

    formats = [".pdf", ".txt", ".docx"]
    quality_bank = ["strong"] * 3 + ["medium"] * 5 + ["weak"] * 2
    submissions, texts_by_assignment, ground_truth = [], {}, []
    quality_of = {}
    for n, (sid, a) in enumerate(chosen, start=1):
        ext = formats[(n - 1) % 3]  # sample_001 = pdf, sample_002 = txt, sample_003 = docx
        file_name = f"sample_{n:03d}{ext}"
        quality = rng.choice(quality_bank)
        text = make_text(rng, a, quality)
        texts_by_assignment.setdefault(a["assignment_id"], []).append((n, text))
        title = f"{a['title']} (student {sid})"
        write_file(SUBMISSIONS_DIR / file_name, text, title)
        submitted = pd.Timestamp(a["due_date"]) - pd.Timedelta(days=rng.randint(0, 5))
        quality_of[f"SUB{n:04d}"] = (quality, a["max_marks"])
        submissions.append({
            "submission_id": f"SUB{n:04d}",
            "student_id": sid,
            "assignment_id": a["assignment_id"],
            "file_name": file_name,
            "file_path": f"data/submissions/{file_name}",
            "submission_format": ext[1:].upper(),
            "submitted_date": submitted.date().isoformat(),
            "status": "pending",
            "ai_score": None,
            "teacher_score": None,
            "plagiarism_risk": None,
            "_quality": quality,
        })

    # Plant 15 near-copy pairs within the same assignment as labelled plagiarism test data.
    by_assignment = {}
    for s in submissions:
        by_assignment.setdefault(s["assignment_id"], []).append(s)
    planted = 0
    for aid, subs in sorted(by_assignment.items()):
        if planted >= 15 or len(subs) < 2:
            continue
        src, dst = subs[0], subs[1]
        base_text = next(t for n, t in texts_by_assignment[aid]
                         if f"sample_{n:03d}" in src["file_name"])
        write_file(SUBMISSIONS_DIR / dst["file_name"], paraphrase_copy(rng, base_text),
                   f"Submission {dst['submission_id']}")
        ground_truth.append({"submission_id": dst["submission_id"],
                             "compared_submission_id": src["submission_id"],
                             "is_plagiarism_label": 1, "note": "synthetic planted near-copy"})
        planted += 1

    # Remove helper columns and write CSVs.
    for s in submissions:
        s.pop("_quality", None)
    assignments_out = [{k: v for k, v in a.items() if not k.startswith("_")} for a in assignments]
    pd.DataFrame(assignments_out).to_csv(DATA_DIR / "assignments.csv", index=False)
    pd.DataFrame(students).to_csv(DATA_DIR / "students.csv", index=False)
    pd.DataFrame(submissions).to_csv(DATA_DIR / "submissions.csv", index=False)
    pd.DataFrame(ground_truth).to_csv(DATA_DIR / "plagiarism_ground_truth.csv", index=False)

    # SIMULATED human reference grades (for the evaluation module only). They are derived from the
    # latent quality bucket used to write each text plus seeded noise. They are NOT real grades.
    reference_rows = []
    for sub_id, (quality, max_marks) in quality_of.items():
        band = {"strong": (0.80, 0.95), "medium": (0.60, 0.75), "weak": (0.30, 0.50)}[quality]
        fraction = rng.uniform(*band)
        reference_rows.append({"submission_id": sub_id, "latent_quality": quality,
                               "simulated_reference_total": round(fraction * max_marks, 1),
                               "max_marks": max_marks, "label": "SIMULATED"})
    pd.DataFrame(reference_rows).to_csv(DATA_DIR / "evaluation_reference_grades.csv", index=False)

    print(f"assignments: {len(assignments_out)}  students: {len(students)}  "
          f"submissions: {len(submissions)}  planted near-copies: {planted}")


if __name__ == "__main__":
    main()
