"""Skill normalisation and counting (counted once per posting)."""

from __future__ import annotations

import re
from collections import Counter

from talent_scout.models import PostingSkills, SkillCount

# Canonical skill -> accepted spellings / aliases.
SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "Python": ("python", "python3", "py"),
    "SQL": ("sql", "ansi sql", "t-sql", "pl/sql"),
    "PostgreSQL": ("postgres", "postgresql", "psql", "postgre sql"),
    "MySQL": ("mysql",),
    "Snowflake": ("snowflake",),
    "BigQuery": ("bigquery", "big query"),
    "Redshift": ("redshift", "amazon redshift"),
    "dbt": ("dbt", "data build tool"),
    "Airflow": ("airflow", "apache airflow"),
    "Spark": ("spark", "pyspark", "apache spark"),
    "Databricks": ("databricks",),
    "Kafka": ("kafka", "apache kafka"),
    "Excel": ("excel", "ms excel", "microsoft excel", "advanced excel"),
    "Power BI": ("power bi", "powerbi"),
    "Tableau": ("tableau",),
    "Looker": ("looker", "looker studio"),
    "R": ("r", "r programming", "rstats"),
    "Pandas": ("pandas",),
    "NumPy": ("numpy",),
    "scikit-learn": ("scikit-learn", "sklearn", "scikit learn"),
    "TensorFlow": ("tensorflow",),
    "PyTorch": ("pytorch", "torch"),
    "Machine Learning": ("machine learning", "ml", "ml models"),
    "Artificial Intelligence": ("ai", "artificial intelligence", "gen ai"),
    "Data Analytics": ("analytics", "data analytics", "business analytics"),
    "Data Modelling": ("modelling", "modeling", "data model", "data modelling", "data modeling"),
    "Reporting": ("reporting", "reports", "dashboards", "dashboarding"),
    "Deep Learning": ("deep learning", "neural networks"),
    "NLP": ("nlp", "natural language processing"),
    "LLM": ("llm", "llms", "large language model", "large language models", "genai", "generative ai"),
    "LangChain": ("langchain",),
    "LangGraph": ("langgraph",),
    "RAG": ("rag", "retrieval augmented generation", "retrieval-augmented generation"),
    "AWS": ("aws", "amazon web services"),
    "Azure": ("azure", "microsoft azure"),
    "GCP": ("gcp", "google cloud", "google cloud platform"),
    "Docker": ("docker", "containers"),
    "Kubernetes": ("kubernetes", "k8s"),
    "Terraform": ("terraform",),
    "Git": ("git", "github", "gitlab"),
    "Java": ("java",),
    "JavaScript": ("javascript", "js"),
    "TypeScript": ("typescript", "ts"),
    "React": ("react", "react.js", "reactjs"),
    "Node.js": ("node.js", "nodejs", "node"),
    "Django": ("django",),
    "Flask": ("flask",),
    "FastAPI": ("fastapi",),
    "Go": ("golang", "go lang"),
    "C++": ("c++", "cpp"),
    "C#": ("c#", "csharp", ".net"),
    "REST APIs": ("rest api", "rest apis", "restful", "api development"),
    "Microservices": ("microservices", "micro-services"),
    "Agile": ("agile", "scrum", "kanban"),
    "Jira": ("jira",),
    "Salesforce": ("salesforce", "sfdc"),
    "SAP": ("sap",),
    "Oracle": ("oracle", "oracle db"),
    "MongoDB": ("mongodb", "mongo"),
    "ETL": ("etl", "elt", "data pipelines", "data pipeline"),
    "Statistics": ("statistics", "statistical", "statistical analysis"),
    "A/B Testing": ("a/b testing", "ab testing", "experimentation"),
    "Data Visualisation": ("data visualization", "data visualisation", "dataviz"),
    "Communication": ("communication skills", "stakeholder management", "stakeholders"),
    "AutoCAD": ("autocad", "auto cad"),
    "SolidWorks": ("solidworks", "solid works"),
    "MATLAB": ("matlab",),
    "Simulink": ("simulink",),
    "ANSYS": ("ansys",),
    "Revit": ("revit",),
    "Six Sigma": ("six sigma", "lean six sigma"),
    "PLC": ("plc", "plc programming"),
    "Hadoop": ("hadoop", "hdfs"),
    "Hive": ("hive", "apache hive"),
    "Scala": ("scala",),
    "Shell": ("bash", "shell scripting", "shell"),
    "Linux": ("linux", "unix"),
    "CI/CD": ("ci/cd", "cicd", "continuous integration"),
    "Unit Testing": ("unit testing", "pytest", "jest", "test driven", "tdd"),
}

_ALIAS_LOOKUP: dict[str, str] = {}
for canonical, aliases in SKILL_ALIASES.items():
    _ALIAS_LOOKUP[canonical.lower()] = canonical
    for alias in aliases:
        _ALIAS_LOOKUP[alias.lower()] = canonical


def canonicalise(skill: str) -> str:
    """Map any spelling to the canonical skill name."""
    key = re.sub(r"\s+", " ", skill.strip().lower())
    if key in _ALIAS_LOOKUP:
        return _ALIAS_LOOKUP[key]
    # Strip a trailing version or parenthetical: "Python 3.11" -> "python"
    base = re.sub(r"[\s(].*$", "", key)
    return _ALIAS_LOOKUP.get(base, skill.strip())


def merge_skill_counts(
    entries: list[PostingSkills], total_postings: int
) -> list[SkillCount]:
    """Count each skill at most once per posting, then rank by count."""
    per_posting: dict[str, set[str]] = {}
    for entry in entries:
        bucket = per_posting.setdefault(entry.posting_id, set())
        for skill in entry.skills:
            cleaned = skill.strip()
            if cleaned:
                bucket.add(canonicalise(cleaned))

    counter: Counter[str] = Counter()
    for skills in per_posting.values():
        counter.update(skills)

    denominator = max(1, total_postings)
    # Sort by count, then name, so equal counts always render in the same order.
    ranked = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    return [
        SkillCount(skill=name, count=count, share=round(count / denominator, 3))
        for name, count in ranked
    ]
