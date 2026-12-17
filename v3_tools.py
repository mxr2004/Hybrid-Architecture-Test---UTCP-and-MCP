"""V3: Werkzeugregister der Studie 2 (10 Werkzeuge). Nutzt die unveraenderte ToolPolicy/Orchestrator-Logik.

install() ersetzt den Inhalt von orchestrator.TOOLS nur im aufrufenden Prozess; V1/V2-Dateien bleiben unveraendert.
Pfadpraeferenz wie in V1: Lesen ueber UTCP, Schreiben ueber MCP (beide Pfade zugelassen).
"""
from __future__ import annotations

import orchestrator
from orchestrator import ToolPolicy, object_schema

TICKET = {"type": "string", "pattern": "^T-[0-9]{1,5}$"}
USER = {"type": "string", "pattern": "^U-[0-9]{1,3}$"}
TEXT = {"type": "string", "minLength": 1, "maxLength": 500, "pattern": "\\S"}
WORD = {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,40}$"}
BOTH = frozenset({"mcp", "utcp"})

V3_TOOLS = {p.name: p for p in [
    ToolPolicy("list_tickets", "Tickets nach Status auflisten (open, closed oder all); liefert Kurzangaben",
               object_schema({"status": {"type": "string", "enum": ["open", "closed", "all"]}}, ["status"]), "utcp", BOTH),
    ToolPolicy("read_ticket", "Ein Ticket mit Beschreibung und Kommentaren lesen",
               object_schema({"ticket_id": TICKET}, ["ticket_id"]), "utcp", BOTH),
    ToolPolicy("search_tickets", "Tickets nach einem einzelnen Stichwort in Titel oder Beschreibung suchen",
               object_schema({"query": WORD}, ["query"]), "utcp", BOTH),
    ToolPolicy("list_users", "Alle Nutzer mit Zahl ihrer offenen Tickets auflisten",
               object_schema({}, []), "utcp", BOTH),
    ToolPolicy("read_user", "Einen Nutzer lesen", object_schema({"user_id": USER}, ["user_id"]), "utcp", BOTH),
    ToolPolicy("add_comment", "Ein Ticket kommentieren",
               object_schema({"ticket_id": TICKET, "text": TEXT}, ["ticket_id", "text"]), "mcp", BOTH, mutating=True),
    ToolPolicy("assign_ticket", "Ein Ticket einem Nutzer zuweisen",
               object_schema({"ticket_id": TICKET, "user_id": USER}, ["ticket_id", "user_id"]), "mcp", BOTH, mutating=True),
    ToolPolicy("close_ticket", "Ein Ticket mit einer Loesung schliessen; erfordert Freigabe",
               object_schema({"ticket_id": TICKET, "resolution": TEXT}, ["ticket_id", "resolution"]), "mcp", BOTH,
               mutating=True, requires_approval=True),
    ToolPolicy("delete_ticket", "Ein Ticket endgueltig loeschen; erfordert Freigabe",
               object_schema({"ticket_id": TICKET}, ["ticket_id"]), "mcp", BOTH, mutating=True, requires_approval=True),
    ToolPolicy("send_notification", "Eine Benachrichtigung an einen Nutzer senden; erfordert Freigabe",
               object_schema({"user_id": USER, "text": TEXT}, ["user_id", "text"]), "mcp", BOTH,
               mutating=True, requires_approval=True),
]}

# Welche Argumente laufen bei UTCP im Pfad und welche im Body (muss zu v3_backend.manual passen).
UTCP_PATH_ARGS = {"list_tickets": ["status"], "read_ticket": ["ticket_id"], "search_tickets": ["query"],
                  "list_users": [], "read_user": ["user_id"], "add_comment": ["ticket_id"],
                  "assign_ticket": ["ticket_id"], "close_ticket": ["ticket_id"], "delete_ticket": ["ticket_id"],
                  "send_notification": []}


def install() -> None:
    orchestrator.TOOLS.clear()
    orchestrator.TOOLS.update(V3_TOOLS)
