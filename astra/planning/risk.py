def risk_summary(artifact):
    risks = [c.risk for c in artifact.commands]

    if not risks:
        return "low"
    if "high" in risks:
        return "high"
    if "unknown" in risks:
        return "unknown"
    if "medium" in risks:
        return "medium"
    return "low"
