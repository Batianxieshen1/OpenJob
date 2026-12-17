"""Domain-specific route modules registered onto the Bottle application."""

from __future__ import annotations

from openjob.web.routes import config, diagnostics, inbox, jobs, resume, stats, workbench


def register_domain_routes(app, srv) -> dict:
	"""Register modular route groups onto `app`, returning exported handler references."""
	exported: dict = {}
	exported.update(diagnostics.register(app, srv) or {})
	jobs.register(app, srv)
	workbench.register(app, srv)
	stats.register(app, srv)
	inbox.register(app, srv)
	resume.register(app, srv)
	config.register(app, srv)
	return exported
