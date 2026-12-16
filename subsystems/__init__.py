"""Grimoire's five subsystems.

Boundary rules:
- s1_presentation only calls s2_gateway.
- s2_gateway is the only subsystem that coordinates the others.
- s3_ai, s4_documents and s5_records never import each other.
"""
