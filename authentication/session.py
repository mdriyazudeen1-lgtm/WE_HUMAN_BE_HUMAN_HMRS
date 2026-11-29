import time

import streamlit as st

from utils.config import SESSION_TIMEOUT_MINUTES


def login(user):
    st.session_state.clear()
    st.session_state["user"] = user
    st.session_state["last_active"] = time.time()


def logout():
    st.session_state.clear()


def current_user():
    user = st.session_state.get("user")
    if not user:
        return None
    if time.time() - st.session_state.get("last_active", 0) > SESSION_TIMEOUT_MINUTES * 60:
        logout()
        st.session_state["timeout_notice"] = True
        return None
    st.session_state["last_active"] = time.time()
    return user
