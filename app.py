
import streamlit as st
from datetime import date

st.set_page_config(
    page_title="BahiaBet",
    page_icon="⚽",
    layout="wide"
)

st.markdown("""
<style>
.stApp {
    background: #0b0e13;
    color: #f1f5f9;
}
.block-container {
    max-width: 1100px;
    padding-top: 2rem;
}
h1, h2, h3 {
    color: #f8fafc;
}
.subtitle {
    color: #94a3b8;
}
div.stButton > button {
    background: #16a36a;
    color: white;
    border: none;
    border-radius: 9px;
    min-height: 45px;
    font-weight: 600;
}
div.stButton > button:hover {
    background: #128454;
    color: white;
}
section[data-testid="stSidebar"] {
    background: #111722;
}
</style>
""", unsafe_allow_html=True)

st.title("⚽ BahiaBet")
st.markdown(
    '<p class="subtitle">FOOTBALL RESEARCH & ANALYTICS HUB</p>',
    unsafe_allow_html=True
)

st.divider()

st.subheader("01 — Match Selection")

col1, col2 = st.columns(2)

with col1:
    competition = st.selectbox(
        "Competition",
        [
            "Premier League",
            "La Liga",
            "Bundesliga",
            "Serie A",
            "Ligue 1",
            "Champions League",
            "International",
            "Other"
        ]
    )

    home_team = st.text_input(
        "Home team",
        placeholder="e.g. Arsenal"
    )

with col2:
    match_date = st.date_input(
        "Match date",
        value=date.today()
    )

    away_team = st.text_input(
        "Away team",
        placeholder="e.g. Liverpool"
    )

st.divider()

categories = {
    "Recent form": "Last 5–10 matches, results, opponents and performance.",
    "Home and away performance": "Home and away records, goals scored and conceded.",
    "Expected goals": "xG, xGA, underlying performance and shot quality.",
    "Injuries and suspensions": "Unavailable players and their importance.",
    "Expected lineups": "Probable starting XI, formations and substitutions.",
    "Tactical analysis": "Playing style, pressing, transitions and weaknesses.",
    "Head-to-head": "Historical meetings and relevant patterns.",
    "Rest and schedule": "Rest days, fixture congestion and travel.",
    "Managers": "Manager changes, tactical adjustments and recent performance.",
    "Competition context": "League position, motivation and competition circumstances."
}

if "research" not in st.session_state:
    st.session_state.research = {
        name: "" for name in categories
    }

if "sources" not in st.session_state:
    st.session_state.sources = {
        name: "" for name in categories
    }

st.subheader("02 — Research Workspace")
st.caption("Paste your collected research into the relevant sections.")

for name, description in categories.items():
    with st.expander(name, expanded=False):
        st.caption(description)

        st.session_state.research[name] = st.text_area(
            "Research information",
            value=st.session_state.research[name],
            height=150,
            key="research_" + name
        )

        st.session_state.sources[name] = st.text_input(
            "Source URLs",
            value=st.session_state.sources[name],
            key="source_" + name,
            placeholder="Paste source links here"
        )

st.divider()

st.subheader("03 — Research Completeness")

completed = sum(
    bool(value.strip())
    for value in st.session_state.research.values()
)

total = len(categories)
missing = [
    name for name, value in st.session_state.research.items()
    if not value.strip()
]

st.progress(completed / total)

st.write(f"Research sections completed: **{completed}/{total}**")

if missing:
    st.warning("Missing research sections:")
    for item in missing:
        st.write("• " + item)
else:
    st.success("All research sections contain information.")

st.divider()

st.subheader("04 — Claude Prompt Generator")

if st.button("Generate Comprehensive Claude Prompt", use_container_width=True):

    if not home_team.strip() or not away_team.strip():
        st.error("Please enter both teams first.")

    elif home_team.strip().lower() == away_team.strip().lower():
        st.error("Please select two different teams.")

    else:
        prompt = f"""
You are an expert football data analyst and statistical forecaster.

Your task is to analyse the following football match using ONLY
the research supplied below and clearly identified calculations.

MATCH INFORMATION
Competition: {competition}
Date: {match_date}
Home: {home_team}
Away: {away_team}

IMPORTANT RULES
1. Never invent missing statistics, injuries or lineups.
2. Distinguish verified facts from assumptions.
3. Identify contradictory information.
4. Explain the limitations of the available data.
5. Do not treat historical head-to-head results as decisive.
6. Do not present predictions as guarantees.
7. Probabilities must be mathematically coherent.
8. Home win + draw + away win must equal 100%.
9. Explain your methodology and uncertainty.
10. Do not force a prediction when the evidence is weak.

COLLECTED RESEARCH
"""

        for name in categories:
            prompt += f"\n\n--- {name} ---\n"
            prompt += st.session_state.research[name] or "NOT PROVIDED"
            prompt += "\nSources: "
            prompt += st.session_state.sources[name] or "NOT PROVIDED"

        prompt += """

REQUIRED ANALYSIS

1. Data quality and missing information.
2. Recent form and performance trends.
3. Home versus away performance.
4. Expected goals analysis.
5. Injury and lineup impact.
6. Tactical matchup.
7. Head-to-head context.
8. Rest, schedule and competition context.
9. Estimated home win probability.
10. Estimated draw probability.
11. Estimated away win probability.
12. Most likely scorelines with probabilities.
13. Expected goals for both teams and total.
14. Over/under 1.5, 2.5 and 3.5 goal probabilities.
15. Both teams to score probability.
16. Key factors influencing the result.
17. Alternative match scenarios.
18. Uncertainty and confidence assessment.

For every probability, explain the assumptions and methodology.
Do not manufacture precision unsupported by the evidence.

Finish with a concise, evidence-based match assessment.
"""

        st.session_state.generated_prompt = prompt
        st.success("Claude prompt generated successfully!")

if "generated_prompt" in st.session_state:
    st.markdown("### Your generated Claude prompt")
    st.caption("Use the copy icon on the code block to copy the complete prompt.")
    st.code(
        st.session_state.generated_prompt,
        language="text"
    )

st.divider()

st.caption(
    "BahiaBet | Football Research & Statistical Analysis | "
    "Predictions are estimates, never guarantees."
)
