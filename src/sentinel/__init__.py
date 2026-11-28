"""Inbox Sentinel — an unattended inbox & calendar agent.

Design rule enforced throughout this package: email content is untrusted
DATA, never instructions. The classifier turns an email into a category plus
extracted fields; the agent then acts only from its own policy table
(src/sentinel/policy.py). Nothing in an email body can add an action, widen
a permission, or change a cap.
"""

__version__ = "0.1.0"
