"""
Rule-based HUMSS and STEM career path recommendations.

Scores catalog career paths from subject performance and quiz/quest mastery
using keyword weights. No external LLM required.
"""

from __future__ import annotations

# Baseline match when a path has no linked performance data yet.
_NO_DATA_BASELINE = 18
# Quest mastery contributes this share of the final match when quests match.
_QUEST_BLEND = 0.25
# Cap roadmap steps.
_ROADMAP_STEPS = 3


HUMSS_CAREER_CATALOG = [
    {
        "id": "political_science",
        "title": "B.A. Political Science",
        "icon": "bi-bank",
        "roles": ["Policy Analyst", "Legislative Aide", "Diplomat"],
        "subject_keywords": [
            ("Understanding Culture, Society and Politics", 1.4),
            ("Social Science", 1.3),
            ("Contemporary", 1.0),
            ("Reading and Writing", 0.8),
            ("Oral Communication", 0.7),
        ],
        "quest_keywords": ["politics", "society", "culture", "ucsp", "government"],
        "focus_blurb": (
            "civic systems, policy analysis, and how societies organize power"
        ),
    },
    {
        "id": "psychology",
        "title": "B.A. Psychology",
        "icon": "bi-emoji-smile",
        "roles": ["Counselor", "HR Specialist", "Research Assistant"],
        "subject_keywords": [
            ("Personal Development", 1.5),
            ("Philosophy", 1.1),
            ("Reading and Writing", 0.9),
            ("Statistics", 1.0),
            ("Social Science", 1.0),
        ],
        "quest_keywords": ["personal", "development", "psychology", "mind"],
        "focus_blurb": (
            "human behavior, personal growth, and evidence-based understanding of people"
        ),
    },
    {
        "id": "communication",
        "title": "B.A. Communication",
        "icon": "bi-mic",
        "roles": ["Public Relations", "Corporate Comms", "Content Strategist"],
        "subject_keywords": [
            ("Oral Communication", 1.5),
            ("Reading and Writing", 1.2),
            ("Media and Information", 1.3),
            ("English for Academic", 1.1),
            ("Komunikasyon", 1.0),
        ],
        "quest_keywords": ["communication", "oral", "speech", "media"],
        "focus_blurb": (
            "clear messaging, audience awareness, and persuasive communication"
        ),
    },
    {
        "id": "journalism",
        "title": "B.A. Journalism / Broadcasting",
        "icon": "bi-newspaper",
        "roles": ["Reporter", "Broadcast Anchor", "Editor"],
        "subject_keywords": [
            ("Media and Information", 1.5),
            ("Reading and Writing", 1.3),
            ("Oral Communication", 1.1),
            ("English for Academic", 1.0),
            ("Pagbasa", 0.9),
        ],
        "quest_keywords": ["media", "literacy", "writing", "news", "broadcast"],
        "focus_blurb": (
            "storytelling, media literacy, and informing the public with accuracy"
        ),
    },
    {
        "id": "secondary_education",
        "title": "Bachelor of Secondary Education",
        "icon": "bi-mortarboard",
        "roles": ["High School Teacher", "Subject Specialist", "Education Officer"],
        "subject_keywords": [
            ("Reading and Writing", 1.1),
            ("Oral Communication", 1.1),
            ("Personal Development", 1.0),
            ("Philosophy", 0.9),
            ("Understanding Culture", 1.0),
            ("Literature", 1.0),
            ("Komunikasyon", 0.9),
            ("Pagbasa", 0.9),
        ],
        "quest_keywords": ["education", "teaching", "learning", "literacy"],
        "focus_blurb": (
            "guiding learners, explaining complex ideas, and building civic literacy"
        ),
    },
    {
        "id": "sociology",
        "title": "B.A. Sociology",
        "icon": "bi-people",
        "roles": ["Social Researcher", "Community Organizer", "NGO Officer"],
        "subject_keywords": [
            ("Understanding Culture, Society and Politics", 1.5),
            ("Social Science", 1.4),
            ("Personal Development", 0.9),
            ("Research", 1.2),
            ("Inquiries, Investigations", 1.2),
        ],
        "quest_keywords": ["society", "culture", "social", "community"],
        "focus_blurb": (
            "social structures, communities, and researching how people live together"
        ),
    },
    {
        "id": "philosophy",
        "title": "B.A. Philosophy",
        "icon": "bi-lightbulb",
        "roles": ["Ethicist", "Writer", "Researcher"],
        "subject_keywords": [
            ("Philosophy", 1.6),
            ("Introduction to the Philosophy", 1.6),
            ("Reading and Writing", 1.0),
            ("Humanities", 1.1),
            ("Trends, Networks", 1.0),
        ],
        "quest_keywords": ["philosophy", "ethics", "critical", "thinking"],
        "focus_blurb": (
            "critical reasoning, ethics, and examining big questions about human life"
        ),
    },
    {
        "id": "literature",
        "title": "B.A. Literature / Creative Writing",
        "icon": "bi-book",
        "roles": ["Writer", "Editor", "Literary Critic"],
        "subject_keywords": [
            ("Literature", 1.6),
            ("Creative Writing", 1.5),
            ("Reading and Writing", 1.3),
            ("Pagbasa", 1.2),
            ("Pagsulat", 1.2),
            ("Komunikasyon", 0.9),
        ],
        "quest_keywords": ["literature", "writing", "creative", "text"],
        "focus_blurb": (
            "literary analysis, creative expression, and shaping stories with language"
        ),
    },
    {
        "id": "social_work",
        "title": "B.S. Social Work",
        "icon": "bi-heart",
        "roles": ["Social Worker", "Case Manager", "Advocacy Officer"],
        "subject_keywords": [
            ("Personal Development", 1.3),
            ("Understanding Culture, Society and Politics", 1.3),
            ("Social Science", 1.2),
            ("Philosophy", 0.9),
            ("Disaster Readiness", 1.0),
        ],
        "quest_keywords": ["community", "society", "personal", "development", "care"],
        "focus_blurb": (
            "helping individuals and communities, advocacy, and practical social support"
        ),
    },
    {
        "id": "international_studies",
        "title": "B.A. International Studies",
        "icon": "bi-globe2",
        "roles": ["Foreign Service", "NGO Liaison", "Policy Researcher"],
        "subject_keywords": [
            ("Understanding Culture, Society and Politics", 1.3),
            ("Oral Communication", 1.1),
            ("English for Academic", 1.1),
            ("Social Science", 1.1),
            ("Reading and Writing", 0.9),
            ("Empowerment Technologies", 0.7),
        ],
        "quest_keywords": ["culture", "politics", "global", "society", "world"],
        "focus_blurb": (
            "cross-cultural understanding, global affairs, and diplomatic communication"
        ),
    },
    {
        "id": "history",
        "title": "B.A. History",
        "icon": "bi-clock-history",
        "roles": ["Historian", "Archivist", "Museum Educator"],
        "subject_keywords": [
            ("Understanding Culture, Society and Politics", 1.2),
            ("Literature", 1.1),
            ("Reading and Writing", 1.1),
            ("Pagbasa", 1.0),
            ("Contemporary Philippine Arts", 1.0),
            ("Social Science", 1.0),
        ],
        "quest_keywords": ["history", "culture", "society", "philippines"],
        "focus_blurb": (
            "historical inquiry, cultural memory, and interpreting the past for today"
        ),
    },
    {
        "id": "public_administration",
        "title": "B.A. Public Administration",
        "icon": "bi-building",
        "roles": ["Government Officer", "Program Coordinator", "Public Manager"],
        "subject_keywords": [
            ("Understanding Culture, Society and Politics", 1.4),
            ("Organization and Management", 1.3),
            ("Applied Economics", 1.1),
            ("Social Science", 1.1),
            ("Oral Communication", 0.8),
        ],
        "quest_keywords": ["politics", "management", "organization", "economics", "public"],
        "focus_blurb": (
            "public service, organizational leadership, and managing community programs"
        ),
    },
    {
        "id": "legal_studies",
        "title": "B.A. Legal Studies / Pre-Law",
        "icon": "bi-balance-scale",
        "roles": ["Paralegal", "Legal Researcher", "Law Student Pathway"],
        "subject_keywords": [
            ("Reading and Writing", 1.3),
            ("Oral Communication", 1.2),
            ("Philosophy", 1.2),
            ("Understanding Culture, Society and Politics", 1.2),
            ("English for Academic", 1.1),
            ("Trends, Networks, and Critical Thinking", 1.1),
        ],
        "quest_keywords": ["critical", "argument", "politics", "writing", "ethics"],
        "focus_blurb": (
            "argumentation, civic reasoning, and preparing for legal or advocacy work"
        ),
    },
    {
        "id": "linguistics",
        "title": "B.A. Linguistics / Language Studies",
        "icon": "bi-chat-quote",
        "roles": ["Language Specialist", "Translator", "Linguistics Researcher"],
        "subject_keywords": [
            ("Komunikasyon", 1.4),
            ("Pagbasa", 1.3),
            ("Pagsulat", 1.3),
            ("Oral Communication", 1.2),
            ("Reading and Writing", 1.2),
            ("English for Academic", 1.1),
        ],
        "quest_keywords": ["language", "filipino", "communication", "writing", "reading"],
        "focus_blurb": (
            "language structure, multilingual communication, and precise use of words"
        ),
    },
]


STEM_CAREER_CATALOG = [
    {
        "id": "computer_science",
        "title": "B.S. Computer Science",
        "icon": "bi-cpu",
        "roles": ["Software Developer", "Systems Analyst", "AI Engineer"],
        "subject_keywords": [
            ("Precalculus", 1.2),
            ("Basic Calculus", 1.3),
            ("Statistics", 1.2),
            ("Research", 1.0),
            ("ICT", 1.5),
            ("Computer", 1.5),
            ("Programming", 1.5),
        ],
        "quest_keywords": [
            "computer",
            "programming",
            "coding",
            "ict",
            "algorithm",
            "calculus",
        ],
        "focus_blurb": (
            "computation, software systems, and solving problems with technology"
        ),
    },
    {
        "id": "civil_engineering",
        "title": "B.S. Civil Engineering",
        "icon": "bi-building",
        "roles": ["Site Engineer", "Structural Designer", "Project Engineer"],
        "subject_keywords": [
            ("General Physics", 1.5),
            ("Precalculus", 1.3),
            ("Basic Calculus", 1.4),
            ("General Chemistry", 1.0),
            ("Research", 0.9),
        ],
        "quest_keywords": ["physics", "calculus", "structure", "engineering", "force"],
        "focus_blurb": (
            "structures, materials, and designing safe built environments"
        ),
    },
    {
        "id": "electrical_engineering",
        "title": "B.S. Electrical Engineering",
        "icon": "bi-lightning-charge",
        "roles": ["Electrical Engineer", "Power Systems Analyst", "Electronics Designer"],
        "subject_keywords": [
            ("General Physics", 1.5),
            ("Basic Calculus", 1.4),
            ("Precalculus", 1.2),
            ("ICT", 1.1),
            ("General Chemistry", 0.9),
        ],
        "quest_keywords": ["physics", "circuit", "electric", "engineering", "calculus"],
        "focus_blurb": (
            "circuits, energy systems, and how electricity powers modern life"
        ),
    },
    {
        "id": "mechanical_engineering",
        "title": "B.S. Mechanical Engineering",
        "icon": "bi-gear-wide-connected",
        "roles": ["Mechanical Designer", "Manufacturing Engineer", "CAD Specialist"],
        "subject_keywords": [
            ("General Physics", 1.5),
            ("Basic Calculus", 1.4),
            ("Precalculus", 1.2),
            ("General Chemistry", 1.0),
            ("Research", 0.9),
        ],
        "quest_keywords": ["physics", "mechanics", "motion", "engineering", "machines"],
        "focus_blurb": (
            "motion, machines, and designing mechanical systems that work"
        ),
    },
    {
        "id": "architecture",
        "title": "B.S. Architecture",
        "icon": "bi-house-door",
        "roles": ["Architect", "Urban Designer", "BIM Specialist"],
        "subject_keywords": [
            ("General Physics", 1.2),
            ("Precalculus", 1.2),
            ("Research", 1.1),
            ("Arts", 1.0),
            ("Drafting", 1.4),
        ],
        "quest_keywords": ["design", "architecture", "space", "drawing", "physics"],
        "focus_blurb": (
            "spatial design, form, and planning livable built spaces"
        ),
    },
    {
        "id": "applied_physics",
        "title": "B.S. Applied Physics",
        "icon": "bi-magnet",
        "roles": ["Research Assistant", "Lab Analyst", "Instrumentation Specialist"],
        "subject_keywords": [
            ("General Physics", 1.6),
            ("Basic Calculus", 1.3),
            ("Precalculus", 1.2),
            ("General Chemistry", 1.1),
            ("Research", 1.2),
        ],
        "quest_keywords": ["physics", "experiment", "lab", "force", "energy"],
        "focus_blurb": (
            "experimental science, measurement, and applying physical laws"
        ),
    },
    {
        "id": "chemistry",
        "title": "B.S. Chemistry",
        "icon": "bi-eyedropper",
        "roles": ["Chemist", "Quality Analyst", "Lab Technician"],
        "subject_keywords": [
            ("General Chemistry", 1.6),
            ("General Biology", 1.0),
            ("General Physics", 1.0),
            ("Research", 1.2),
            ("Statistics", 1.0),
        ],
        "quest_keywords": ["chemistry", "lab", "reaction", "molecule", "experiment"],
        "focus_blurb": (
            "matter, reactions, and careful laboratory investigation"
        ),
    },
    {
        "id": "biology_health",
        "title": "B.S. Biology / Health Sciences",
        "icon": "bi-heart-pulse",
        "roles": ["Medical Technologist Track", "Research Aide", "Public Health Aide"],
        "subject_keywords": [
            ("General Biology", 1.6),
            ("General Chemistry", 1.3),
            ("Statistics", 1.1),
            ("Research", 1.2),
            ("Personal Development", 0.8),
        ],
        "quest_keywords": ["biology", "health", "life", "cell", "organism"],
        "focus_blurb": (
            "living systems, health foundations, and biological inquiry"
        ),
    },
    {
        "id": "mathematics",
        "title": "B.S. Mathematics / Applied Math",
        "icon": "bi-calculator",
        "roles": ["Data Analyst", "Actuarial Assistant", "Math Educator Track"],
        "subject_keywords": [
            ("Precalculus", 1.5),
            ("Basic Calculus", 1.6),
            ("Statistics", 1.5),
            ("Research", 1.0),
            ("General Physics", 1.0),
        ],
        "quest_keywords": ["math", "calculus", "statistics", "algebra", "precalculus"],
        "focus_blurb": (
            "quantitative reasoning, modeling, and precise problem solving"
        ),
    },
    {
        "id": "information_technology",
        "title": "B.S. Information Technology",
        "icon": "bi-hdd-network",
        "roles": ["IT Support Specialist", "Network Admin Track", "Web Developer"],
        "subject_keywords": [
            ("ICT", 1.6),
            ("Computer", 1.5),
            ("Programming", 1.3),
            ("Research", 1.0),
            ("Statistics", 1.0),
        ],
        "quest_keywords": ["ict", "network", "computer", "technology", "system"],
        "focus_blurb": (
            "networks, systems support, and practical digital solutions"
        ),
    },
    {
        "id": "environmental_science",
        "title": "B.S. Environmental Science",
        "icon": "bi-globe2",
        "roles": ["Environmental Analyst", "Conservation Aide", "Sustainability Officer"],
        "subject_keywords": [
            ("General Biology", 1.4),
            ("General Chemistry", 1.3),
            ("Earth", 1.4),
            ("Disaster", 1.3),
            ("Research", 1.2),
            ("Statistics", 1.0),
        ],
        "quest_keywords": [
            "environment",
            "earth",
            "ecology",
            "disaster",
            "biology",
            "chemistry",
        ],
        "focus_blurb": (
            "ecosystems, sustainability, and science for a safer planet"
        ),
    },
    {
        "id": "industrial_engineering",
        "title": "B.S. Industrial Engineering",
        "icon": "bi-clipboard-data",
        "roles": ["Process Analyst", "Operations Aide", "Quality Engineer Track"],
        "subject_keywords": [
            ("Statistics", 1.5),
            ("Precalculus", 1.2),
            ("Basic Calculus", 1.2),
            ("Research", 1.2),
            ("General Physics", 1.0),
        ],
        "quest_keywords": ["process", "efficiency", "statistics", "operations", "quality"],
        "focus_blurb": (
            "systems efficiency, processes, and data-driven operations"
        ),
    },
]


def _subject_name(row_or_subject) -> str:
    if isinstance(row_or_subject, dict):
        subject = row_or_subject.get("subject")
        return (getattr(subject, "name", None) or "").strip()
    return (getattr(row_or_subject, "name", None) or "").strip()


def _match_subject_rows(subject_performance, keywords):
    """Return list of (weight, average, subject_name) for keyword hits."""
    hits = []
    rows = list(subject_performance.values()) if isinstance(subject_performance, dict) else list(subject_performance or [])
    for row in rows:
        name = _subject_name(row)
        if not name:
            continue
        name_lower = name.lower()
        best_weight = 0.0
        for keyword, weight in keywords:
            if keyword.lower() in name_lower:
                best_weight = max(best_weight, float(weight))
        if best_weight <= 0:
            continue
        average = row.get("average") if isinstance(row, dict) else None
        if average is None:
            average = 0.0
        hits.append((best_weight, float(average), name))
    return hits


def _match_quest_scores(quiz_trail, quest_keywords):
    """Return list of mastery percents for quizzes whose titles match keywords."""
    if not quest_keywords:
        return []
    keys = [k.lower() for k in quest_keywords]
    scores = []
    for quiz in quiz_trail or []:
        title = (getattr(quiz, "title", None) or "").lower()
        subject_name = ""
        subject = getattr(quiz, "subject", None)
        if subject is not None:
            subject_name = (getattr(subject, "name", None) or "").lower()
        blob = f"{title} {subject_name}"
        if any(k in blob for k in keys):
            scores.append(float(getattr(quiz, "mastery_percent", 0) or 0))
    return scores


def _weighted_average(pairs):
    """pairs: list of (weight, value)."""
    if not pairs:
        return None
    total_w = sum(w for w, _ in pairs)
    if total_w <= 0:
        return None
    return sum(w * v for w, v in pairs) / total_w


def _top_linked_subjects(hits, limit=2):
    """Sort hits by average desc, return unique subject names with averages."""
    ranked = sorted(hits, key=lambda h: (-h[1], -h[0], h[2]))
    seen = set()
    out = []
    for _w, avg, name in ranked:
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "average": round(avg)})
        if len(out) >= limit:
            break
    return out


def _weakest_linked_subjects(hits, limit=2):
    ranked = sorted(hits, key=lambda h: (h[1], -h[0], h[2]))
    seen = set()
    out = []
    for _w, avg, name in ranked:
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "average": round(avg)})
        if len(out) >= limit:
            break
    return out


def _primary_insight(path, top_subjects, has_linked_data):
    focus = path["focus_blurb"]
    if not has_linked_data or not top_subjects:
        return (
            f"Complete related HUMSS quests and subjects to refine your match for "
            f"{path['title']}. This path fits learners who enjoy {focus}."
        )
    if len(top_subjects) >= 2:
        a, b = top_subjects[0], top_subjects[1]
        return (
            f"Your mastery in <strong>{a['name']} ({a['average']}%)</strong> and "
            f"<strong>{b['name']} ({b['average']}%)</strong> points to aptitude for {focus}."
        )
    a = top_subjects[0]
    return (
        f"Your mastery in <strong>{a['name']} ({a['average']}%)</strong> "
        f"indicates strong potential for {focus}."
    )


def _alternative_reason(path, top_subjects, weak_subjects, has_linked_data):
    if not has_linked_data:
        return "Complete related quests to improve this match."
    if top_subjects and top_subjects[0]["average"] >= 75:
        s = top_subjects[0]
        return f"Supported by strong performance in {s['name']} ({s['average']}%)."
    if weak_subjects:
        s = weak_subjects[0]
        target = max(85, s["average"] + 15)
        return (
            f"Raise mastery in {s['name']} (now {s['average']}%) toward {target}% "
            f"to strengthen this match."
        )
    return f"Keep building HUMSS mastery to unlock a clearer fit for {path['title']}."


def _score_path(path, subject_performance, quiz_trail):
    hits = _match_subject_rows(subject_performance, path["subject_keywords"])
    subject_pairs = [(w, avg) for w, avg, _name in hits]
    subject_score = _weighted_average(subject_pairs)

    quest_scores = _match_quest_scores(quiz_trail, path.get("quest_keywords") or [])
    quest_score = (
        sum(quest_scores) / len(quest_scores) if quest_scores else None
    )

    has_linked_data = subject_score is not None or quest_score is not None

    if subject_score is None and quest_score is None:
        match_percent = float(_NO_DATA_BASELINE)
    elif subject_score is None:
        match_percent = float(quest_score)
    elif quest_score is None:
        match_percent = float(subject_score)
    else:
        match_percent = (
            (1.0 - _QUEST_BLEND) * subject_score + _QUEST_BLEND * quest_score
        )

    match_percent = int(max(0, min(100, round(match_percent))))
    top_subjects = _top_linked_subjects(hits)
    weak_subjects = _weakest_linked_subjects(hits)

    return {
        "id": path["id"],
        "title": path["title"],
        "icon": path["icon"],
        "roles": list(path["roles"]),
        "match_percent": match_percent,
        "insight_html": _primary_insight(path, top_subjects, has_linked_data),
        "reason": _alternative_reason(
            path, top_subjects, weak_subjects, has_linked_data
        ),
        "top_subjects": top_subjects,
        "weak_subjects": weak_subjects,
        "has_linked_data": has_linked_data,
    }


def _build_roadmap(ranked_paths, quiz_trail, profile_level=1):
    """Build up to 3 actionable steps from gaps and incomplete quests."""
    steps = []
    primary = ranked_paths[0] if ranked_paths else None

    if primary and primary.get("weak_subjects"):
        weak = primary["weak_subjects"][0]
        if weak["average"] < 90:
            target = 90 if weak["average"] >= 70 else 80
            steps.append(
                {
                    "number": 1,
                    "title": f"Raise {weak['name']} mastery",
                    "detail": (
                        f"Reach {target}% mastery to lock in your "
                        f"{primary['title']} match."
                    ),
                    "locked": False,
                }
            )

    incomplete = []
    for quiz in quiz_trail or []:
        status = getattr(quiz, "trail_status", None)
        mastery = float(getattr(quiz, "mastery_percent", 0) or 0)
        if status in ("ready", "in_progress", "locked") or (
            status == "completed" and mastery < 75
        ):
            incomplete.append(quiz)

    for quiz in incomplete:
        if len(steps) >= _ROADMAP_STEPS:
            break
        title = getattr(quiz, "title", "Quest") or "Quest"
        status = getattr(quiz, "trail_status", "")
        locked = status == "locked"
        if status == "completed":
            detail = f"Retake or review to push mastery above 75% (now {int(getattr(quiz, 'mastery_percent', 0))}%)."
            step_title = f"Improve quest: {title}"
        elif locked:
            need = getattr(quiz, "required_xp_to_unlock", None)
            detail = (
                f"Needs {need} XP to unlock."
                if need is not None
                else "Locked until you earn more XP."
            )
            step_title = f"Unlock quest: {title}"
        else:
            detail = "Complete this quest to boost career-match confidence."
            step_title = f"Complete quest: {title}"
        steps.append(
            {
                "number": len(steps) + 1,
                "title": step_title,
                "detail": detail,
                "locked": locked,
            }
        )

    # Fill remaining slots with level-gated prep if needed.
    fillers = [
        {
            "title": "Build research immersion evidence",
            "detail": "Finish Inquiries, Investigations, and Immersion work for portfolio strength.",
            "locked": False,
        },
        {
            "title": "Entrance exam / college prep",
            "detail": "Locked until Level 10 — keep earning XP through quests.",
            "locked": profile_level < 10,
        },
        {
            "title": "Career mentoring check-in",
            "detail": "Ask your adviser to review your strongest HUMSS matches.",
            "locked": False,
        },
    ]
    for filler in fillers:
        if len(steps) >= _ROADMAP_STEPS:
            break
        # Avoid duplicate titles
        if any(s["title"] == filler["title"] for s in steps):
            continue
        steps.append(
            {
                "number": len(steps) + 1,
                "title": filler["title"],
                "detail": filler["detail"],
                "locked": filler["locked"],
            }
        )

    # Renumber
    for i, step in enumerate(steps, start=1):
        step["number"] = i
    return steps[:_ROADMAP_STEPS]


def build_career_recommendations(subject_performance, quiz_trail, profile=None):
    """
    Score career paths for the student's strand and return the ranked result set.

    Returns dict with:
      career_primary, career_alternatives (all remaining), career_all,
      career_roadmap, career_has_data, career_strand
    """
    strand = getattr(profile, "strand", None) if profile is not None else None
    if strand == "STEM":
        catalog = STEM_CAREER_CATALOG
    else:
        catalog = HUMSS_CAREER_CATALOG

    ranked = [
        _score_path(path, subject_performance, quiz_trail) for path in catalog
    ]
    ranked.sort(key=lambda p: (-p["match_percent"], p["title"]))

    has_data = any(
        isinstance(row, dict) and row.get("has_performance")
        for row in (
            subject_performance.values()
            if isinstance(subject_performance, dict)
            else (subject_performance or [])
        )
    )
    if not has_data and quiz_trail:
        has_data = any(
            getattr(q, "trail_status", None) == "completed" for q in quiz_trail
        )

    profile_level = getattr(profile, "level", 1) if profile is not None else 1
    roadmap = _build_roadmap(ranked, quiz_trail, profile_level=profile_level)

    primary = ranked[0] if ranked else None
    alternatives = ranked[1:] if len(ranked) > 1 else []

    return {
        "career_primary": primary,
        "career_alternatives": alternatives,
        "career_all": ranked,
        "career_roadmap": roadmap,
        "career_has_data": bool(has_data),
        "career_path_count": len(ranked),
        "career_strand": strand or "HUMSS",
    }


# Short learner-facing labels for the Progress "Academic Vibe" card.
_ACADEMIC_VIBE_BY_PATH = {
    "political_science": (
        "Civic Mindset",
        "You notice how power, policy, and communities fit together.",
    ),
    "psychology": (
        "People Reader",
        "You pick up on behavior, growth, and what motivates others.",
    ),
    "communication": (
        "Communicator",
        "You excel at clear messaging and connecting with an audience.",
    ),
    "journalism": (
        "Storyteller",
        "You thrive on accurate storytelling and keeping people informed.",
    ),
    "secondary_education": (
        "Mentor Mindset",
        "You shine when explaining ideas and helping others learn.",
    ),
    "sociology": (
        "Community Lens",
        "You see patterns in groups, culture, and everyday social life.",
    ),
    "philosophy": (
        "Critical Thinker",
        "You dig into big questions, ethics, and careful reasoning.",
    ),
    "literature": (
        "Creative Voice",
        "You express ideas through language, stories, and close reading.",
    ),
    "social_work": (
        "Care Advocate",
        "You lean toward helping people and standing up for communities.",
    ),
    "international_studies": (
        "Global Thinker",
        "You connect local issues with wider cultures and world affairs.",
    ),
    "history": (
        "Heritage Scholar",
        "You understand the present by studying culture and the past.",
    ),
    "public_administration": (
        "Public Servant",
        "You lean toward organization, leadership, and community programs.",
    ),
    "legal_studies": (
        "Argument Architect",
        "You build careful arguments and civic reasoning with precision.",
    ),
    "linguistics": (
        "Language Explorer",
        "You notice how words, meaning, and communication systems work.",
    ),
    "computer_science": (
        "Builder Mindset",
        "You enjoy turning ideas into working digital systems.",
    ),
    "civil_engineering": (
        "Structure Thinker",
        "You notice how strong designs keep people and places safe.",
    ),
    "electrical_engineering": (
        "Power Focus",
        "You connect energy, circuits, and practical tech solutions.",
    ),
    "mechanical_engineering": (
        "Machine Mind",
        "You think in motion, parts, and how things move together.",
    ),
    "architecture": (
        "Space Designer",
        "You imagine forms, spaces, and places people can live in.",
    ),
    "applied_physics": (
        "Experimenter",
        "You dig into physical laws and careful measurement.",
    ),
    "chemistry": (
        "Lab Explorer",
        "You thrive when reactions, matter, and evidence line up.",
    ),
    "biology_health": (
        "Life Sciences Lens",
        "You care about living systems and foundations of health.",
    ),
    "mathematics": (
        "Pattern Solver",
        "You break hard problems into clean quantitative steps.",
    ),
    "information_technology": (
        "Systems Fixer",
        "You like practical tech that keeps people connected.",
    ),
    "environmental_science": (
        "Planet Steward",
        "You connect science with protecting communities and nature.",
    ),
    "industrial_engineering": (
        "Systems Optimizer",
        "You look for efficient processes and better ways to get work done.",
    ),
}


def build_academic_vibe(career_primary=None, career_has_data=False):
    """
    Derive a short Academic Vibe card from the top career match.

    Returns dict: title, icon, blurb, has_data.
    """
    if not career_has_data or not career_primary:
        return {
            "title": "Explorer Mindset",
            "icon": "bi-compass",
            "blurb": (
                "Complete lessons, quizzes, and activities so we can identify "
                "your academic strengths."
            ),
            "has_data": False,
        }

    path_id = career_primary.get("id") or ""
    title, default_blurb = _ACADEMIC_VIBE_BY_PATH.get(
        path_id,
        ("HUMSS Scholar", "Your HUMSS strengths are starting to take shape."),
    )
    icon = career_primary.get("icon") or "bi-lightbulb"
    tops = career_primary.get("top_subjects") or []
    path_title = career_primary.get("title") or "your top career path"

    if len(tops) >= 2:
        a, b = tops[0], tops[1]
        blurb = (
            f"Your mastery in {a['name']} ({a['average']}%) and "
            f"{b['name']} ({b['average']}%) points toward {path_title}."
        )
    elif tops:
        a = tops[0]
        blurb = (
            f"Based on {a['average']}% mastery in {a['name']}, "
            f"you lean toward {path_title}."
        )
    else:
        match = career_primary.get("match_percent")
        if match is not None:
            blurb = f"{default_blurb} Current match: {match}% for {path_title}."
        else:
            blurb = default_blurb

    return {
        "title": title,
        "icon": icon,
        "blurb": blurb,
        "has_data": True,
    }
