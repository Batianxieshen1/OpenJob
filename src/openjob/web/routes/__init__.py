"""Domain-specific route modules registered onto the Bottle application."""

from __future__ import annotations

from openjob.web.routes import config, diagnostics, inbox, resume, stats


def register_domain_routes(app, srv) -> dict:
	"""Register modular route groups onto `app`, returning exported handler references."""
	exported: dict = {}
	exported.update(diagnostics.register(app, srv) or {})
	stats.register(app, srv)
	inbox.register(app, srv)
	resume.register(app, srv)
	config.register(app, srv)
	return exported
