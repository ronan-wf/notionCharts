# app.py
import io
import pandas as pd
import streamlit as st
from datetime import datetime
import altair as alt

st.set_page_config(page_title="Actual vs Target per Team", layout="wide")

st.title("Actual vs Target per Team (Monthly)")

# ---------------------------
# Helpers
# ---------------------------

def clean_currency(series: pd.Series) -> pd.Series:
    """
    Parse currencies like €84,895.04, 1,234.56, (2,500), etc. -> float rounded to 2 dp.
    """
    s = series.astype(str).str.strip()

    # Parentheses = negative
    s = s.str.replace(r"^\((.*)\)$", r"-\1", regex=True)

    # Remove spaces and currency symbols; keep digits, minus and dot
    # - remove commas (thousands), euro, dollar, spaces
    s = (
        s.str.replace(r"[€$,]", "", regex=True)
         .str.replace(r"\s+", "", regex=True)
    )

    # If some rows have decimal commas (e.g. "1.234,56"), normalize:
    # If both '.' and ',' exist: last one is decimal separator
    def normalize_decimal_commas(x: str) -> str:
        if "." in x and "," in x:
            last_dot = x.rfind(".")
            last_com = x.rfind(",")
            if last_dot > last_com:
                # dot is decimal, strip commas
                return x.replace(",", "")
            else:
                # comma is decimal -> remove dots (thousands), change comma to dot
                return x.replace(".", "").replace(",", ".")
        elif "," in x and "." not in x:
            # treat as thousands (just remove)
            return x.replace(",", "")
        return x

    s = s.apply(normalize_decimal_commas)

    nums = pd.to_numeric(s, errors="coerce").fillna(0.0).round(2)
    return nums

@st.cache_data
def load_and_prepare(df: pd.DataFrame) -> pd.DataFrame:
    # Normalize column names we need; ensure they exist
    required = ["Month", "Team", "Actual Amount (€)", "Target (€)"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise ValueError(f"Missing columns: {missing}. Found: {list(df.columns)}")

    # Fix common month typos before parsing
    df["Month"] = (
        df["Month"]
        .astype(str)
        .str.replace("Febuary", "February", case=False, regex=False)
        .str.strip()
    )

    # Parse to datetime (month start)
    df["Month"] = pd.to_datetime(df["Month"], errors="coerce")
    if df["Month"].isna().all():
        raise ValueError("Could not parse any Month values. Check date formats.")

    # Floor to month start
    df["Month"] = df["Month"].dt.to_period("M").dt.to_timestamp()

    # Team fallback
    df["Team"] = df["Team"].fillna("Unspecified").replace("", "Unspecified")

    # Clean currency columns
    df["Actual_num"] = clean_currency(df["Actual Amount (€)"])
    df["Target_num"] = clean_currency(df["Target (€)"])

    # Aggregate duplicates by Team + Month
    agg = (
        df.groupby(["Team", "Month"], as_index=False)[["Actual_num", "Target_num"]]
        .sum()
        .round(2)
    )

    # Build a continuous month axis from global min..max
    min_m = agg["Month"].min()
    max_m = agg["Month"].max()
    full_months = pd.date_range(min_m, max_m, freq="MS")

    # Reindex per team to ensure continuous months (fill missing with 0)
    out_frames = []
    for team, g in agg.groupby("Team"):
        g = g.set_index("Month").reindex(full_months)
        g["Team"] = team
        g.index.name = "Month"
        g = g.reset_index()
        g = g.rename(columns={"index": "Month"})
        g[["Actual_num", "Target_num"]] = g[["Actual_num", "Target_num"]].fillna(0.0)
        out_frames.append(g)

    agg_full = pd.concat(out_frames, ignore_index=True)
    agg_full = agg_full.sort_values(["Team", "Month"]).reset_index(drop=True)
    return agg_full

# ---------------------------
# Input
# ---------------------------

uploaded = st.file_uploader("Upload CSV", type=["csv"])
if uploaded is None:
    st.info("Upload a CSV with columns: Month, Team, Actual Amount (€), Target (€)")
    st.stop()

try:
    df_raw = pd.read_csv(uploaded)
except Exception as e:
    st.error(f"Could not read CSV: {e}")
    st.stop()

try:
    data = load_and_prepare(df_raw)
except Exception as e:
    st.error(str(e))
    st.stop()

# Sidebar controls
teams = sorted(data["Team"].unique())
sel_teams = st.sidebar.multiselect("Teams to show", teams, default=teams)
label_fmt = st.sidebar.selectbox("Month label format", ["%Y-%m", "%b %Y", "%Y %b"], index=1)
show_altair_overlay = st.sidebar.checkbox("Use Altair area (Actual) + line (Target) overlay", value=True)

# Filter
data = data[data["Team"].isin(sel_teams)].copy()

# Show a quick table (optional)
with st.expander("Preview grouped data"):
    st.dataframe(
        data.rename(columns={"Actual_num": "Actual (€)", "Target_num": "Target (€)"}),
        use_container_width=True,
    )

# ---------------------------
# Charts per team
# ---------------------------

for team in sel_teams:
    team_df = (
        data[data["Team"] == team]
        .sort_values("Month")
        .set_index("Month")[["Actual_num", "Target_num"]]
        .rename(columns={"Actual_num": "Actual", "Target_num": "Target"})
    )

    st.subheader(team)
    
    plot_df = (
    team_df.reset_index()
           .melt(id_vars="Month",
                 value_vars=["Actual", "Target"],
                 var_name="Series",
                 value_name="Value")
    )
    
    color_scale = alt.Scale(
        domain=["Actual", "Target"],
        range=["#1f77b4", "#FFD166"]   # blue, yellow
    )
    
    base = alt.Chart(plot_df).encode(
        x=alt.X("Month:T", title="Month"),
        color=alt.Color("Series:N", scale=color_scale, legend=alt.Legend(title="")),
    )
    
    area_actual = base.transform_filter(
        alt.datum.Series == "Actual"
    ).mark_area(opacity=0.45, interpolate="monotone").encode(
        y=alt.Y("Value:Q", title="€")
    )
    
    line_target = base.transform_filter(
        alt.datum.Series == "Target"
    ).mark_line(strokeWidth=2, interpolate="monotone").encode(
        y="Value:Q"
    )
    
    points = base.transform_filter(
        alt.datum.Series == "Target"
    ).mark_point(size=30).encode(
        y="Value:Q"
    )
    
    chart = (area_actual + line_target + points).properties(height=280).interactive()
    st.altair_chart(chart, use_container_width=True)
    
    
    #st.area_chart(team_df, use_container_width=True)
    st.success("Done.")

   #'''
   #if show_altair_overlay:
   #    # Altair: area (Actual) + line (Target)
   #    plot_df = team_df.reset_index().copy()
   #    plot_df["Month_label"] = plot_df["Month"].dt.strftime(label_fmt)

   #    base = alt.Chart(plot_df).encode(
   #        x=alt.X("Month:T", axis=alt.Axis(format="%Y-%m", title="Month"))
   #    )

   #    area_actual = base.mark_area(opacity=0.4).encode(
   #        y=alt.Y("Actual:Q", title="€"),
   #        tooltip=[
   #            alt.Tooltip("Month_label:N", title="Month"),
   #            alt.Tooltip("Actual:Q", title="Actual", format=",.2f"),
   #            alt.Tooltip("Target:Q", title="Target", format=",.2f"),
   #        ],
   #        color=alt.value("#1f77b4"),
   #    )

   #    line_target = base.mark_line(strokeWidth=2).encode(
   #        y="Target:Q",
   #        color=alt.value("#d62728"),
   #    )

   #    points = base.mark_point(size=30).encode(
   #        y="Target:Q",
   #        color=alt.value("#d62728"),
   #    )

   #    chart = (area_actual + line_target + points).properties(height=280).interactive()
   #    st.altair_chart(chart, use_container_width=True)

   ## Always provide a native Streamlit area chart option (both series shaded)
   #with st.expander("Streamlit area_chart version"):
   #    st.area_chart(team_df, use_container_width=True)
