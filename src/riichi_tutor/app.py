"""組裝網站並啟動：python -m riichi_tutor"""
import os

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .web.api import (
    STATIC_DIR,
    api_analyze,
    api_auth_login,
    api_auth_logout,
    api_auth_me,
    api_auth_register,
    api_discard,
    api_dispute,
    api_health,
    api_learning_dashboard,
    api_learning_history,
    api_new_game,
    api_next_hand,
    api_next_turn,
    api_practice_analysis,
    serve_favicon,
    serve_frontend,
)

server = FastAPI(title="riichi-tutor")
server.add_route("/", serve_frontend, methods=["GET"])
server.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
server.add_route("/favicon.ico", serve_favicon, methods=["GET"])
server.add_route("/api/health", api_health, methods=["GET"])
server.add_route("/api/auth/me", api_auth_me, methods=["GET"])
server.add_route("/api/auth/register", api_auth_register, methods=["POST"])
server.add_route("/api/auth/login", api_auth_login, methods=["POST"])
server.add_route("/api/auth/logout", api_auth_logout, methods=["POST"])
server.add_route("/api/game/new", api_new_game, methods=["POST"])
server.add_route("/api/game/discard", api_discard, methods=["POST"])
server.add_route("/api/game/next-hand", api_next_hand, methods=["POST"])
server.add_route("/api/game/action", api_discard, methods=["POST"])
server.add_route("/api/game/next", api_next_turn, methods=["POST"])
server.add_route("/api/game/analysis", api_practice_analysis, methods=["POST"])
server.add_route("/api/game/dispute", api_dispute, methods=["POST"])
server.add_route("/api/analyze_position", api_analyze, methods=["POST"])
server.add_route("/api/learning/history", api_learning_history, methods=["POST"])
server.add_route("/api/learning/dashboard", api_learning_dashboard, methods=["POST"])


def main():
    uvicorn.run(server, host="127.0.0.1", port=int(os.getenv("PORT", "7860")), log_level="info")


if __name__ == "__main__":
    main()
