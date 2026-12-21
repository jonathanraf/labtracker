"""Lab case tracker: a stdlib-only web app for in-house dental labs.

Runs on a dedicated Windows PC on the practice's LAN. Stores lab cases in SQLite, looks up
patients through the Open Dental API (read-only), and serves a case calendar and detail view
to the workstations listed in the config.
"""
__version__ = "0.1.0.dev"
