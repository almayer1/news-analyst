import streamlit as st
import requests

@st.cache_data
def fetch_reports():
    try:
        response = requests.get("http://localhost:8000/reports", timeout=5)
        return response.json()
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
        return []

st.title("News Analyst Agent")

# Sidebar — past reports

# Main - research input
goal = st.text_input("Research a topic")

if st.button("Submit"):
    if not goal.strip():
        st.warning("Enter a topic first.")
        st.stop()

    st.cache_data.clear()
    try:
        with st.spinner("Thinking..."):
            response = requests.post("http://localhost:8000/research", json={"goal": goal})
    except requests.exceptions.ConnectionError:
        st.error("Could not reach the API. Check that it is running.")
        st.stop()

    if response.ok:
        report = response.json()
        st.header(report["goal"])
        st.write(report["conclusion"])
        for p in report["perspectives"]:
            st.write(f"**{p['name']}**: {p['summary']}")
        for s in report["sources"]:
            st.markdown(f"[{s['title']}]({s['url']})")
    else:
        try:
            detail = response.json()["detail"]
        except (ValueError, KeyError):
            detail = "Something went wrong. Check the terminal for details."
        st.error(f"Could not finish the report. {detail}")

with st.expander("Past Records"):
    reports = fetch_reports()   
    for report in reports:
        with st.expander(report["goal"]):
            st.header(report["goal"])
            st.write(report["conclusion"])
            for p in report["perspectives"]:
                st.write(f"**{p['name']}**: {p['summary']}")
            for s in report["sources"]:
                st.markdown(f"[{s['title']}]({s['url']})")