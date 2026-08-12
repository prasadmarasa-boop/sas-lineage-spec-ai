
import re
import pandas as pd

def load_spec(uploaded_file):
    df = pd.read_excel(uploaded_file)
    df.columns = [str(c).strip() for c in df.columns]
    return df

def tokens(text):
    if text is None:
        return set()
    text = str(text).upper()
    raw = set(re.findall(r"\b[A-Z_][A-Z0-9_]*(?:\.[A-Z_][A-Z0-9_]*)*\b", text))
    out = set(raw)
    for t in raw:
        out.update(t.split("."))
    return out

def compare_to_spec(lineage_rows, spec_df):
    """Compare parser output against specification.
    
    Spec comparison respects parser confidence levels:
    - High confidence: Can return MATCH/MISMATCH
    - Low/Medium confidence: Return REVIEW REQUIRED unless can be proven
    - Multiple sources: Treated as ambiguous, requires review unless spec source is uniquely identified
    """
    spec_map = {
        str(r["Variable"]).strip().upper(): r
        for _, r in spec_df.iterrows()
        if pd.notna(r.get("Variable"))
    }
    results = []
    for row in lineage_rows:
        var = row["variable"].upper()
        spec = spec_map.get(var)
        if spec is None:
            results.append({**row, "status": "REVIEW REQUIRED",
                            "review_note": "Variable not found in uploaded specification."})
            continue

        confidence = str(row.get("confidence", "High")).lower()
        pc = str(row.get("classification","")).lower()
        so = str(spec.get("Origin","")).lower()
        class_match = (
            (pc == "assigned" and "assign" in so) or
            (pc in {"derived","constant"} and "deriv" in so)
        )

        spec_source = str(spec.get("Source","") or "").upper().strip()
        prog_text = (str(row.get("immediate_source","")) + " " +
                     str(row.get("ultimate_source",""))).upper()

        st = tokens(spec_source)
        pt = tokens(prog_text)
        meaningful = {x for x in st if x not in {"SDTM","ADAM","RAW"}}
        source_match = (not spec_source) or bool(meaningful & pt)
        
        # Check for multiple sources (ambiguous lineage)
        has_multiple_sources = "|" in str(row.get("ultimate_source", ""))
        
        # Confidence-based decision logic
        if confidence == "low" or has_multiple_sources:
            # Low confidence or ambiguous - require review unless can prove match
            if class_match and source_match:
                # Even with low confidence, if both match, we can trust it if it's deterministic
                if not has_multiple_sources:
                    # No multiple sources, single match - can be MATCH
                    status = "MATCH"
                    note = "Origin and source match, though parser confidence is low. Verify logic carefully."
                else:
                    # Multiple sources - be conservative
                    # Check if the spec source is uniquely among the candidates
                    candidates = str(row.get("ultimate_source", "")).split(" | ")
                    spec_sources_tokens = {x for x in meaningful}
                    
                    # See if all candidates could match the spec
                    all_candidates_match = all(
                        bool(spec_sources_tokens & tokens(cand)) 
                        for cand in candidates
                    )
                    
                    if len(candidates) == 1 or all_candidates_match:
                        # All candidates match spec, or single candidate
                        status = "REVIEW REQUIRED"
                        note = f"Multiple source candidates found: {row.get('ultimate_source')}. All could match spec source '{spec_source}'. Manual review recommended."
                    else:
                        status = "REVIEW REQUIRED"
                        note = f"Ambiguous lineage with multiple candidates: {row.get('ultimate_source')}. Cannot definitively match to spec source '{spec_source}'."
            elif not class_match:
                status = "MISMATCH"
                note = f"Program classification '{row.get('classification')}' differs from spec origin '{spec.get('Origin','')}'."
            else:
                status = "REVIEW REQUIRED"
                note = f"Low parser confidence for '{var}'. Program lineage '{row.get('ultimate_source') or row.get('immediate_source')}' may not match documented source '{spec_source}'. Manual verification needed."
        else:
            # High confidence - use original logic
            if class_match and source_match:
                status = "MATCH"
                note = "Origin and source are consistent with the implemented lineage."
            elif not class_match:
                status = "MISMATCH"
                note = f"Program classification '{row.get('classification')}' differs from spec origin '{spec.get('Origin','')}'."
            else:
                status = "MISMATCH"
                note = f"Program lineage '{row.get('ultimate_source') or row.get('immediate_source')}' does not match documented source '{spec_source}'."

        results.append({
            **row,
            "spec_origin": spec.get("Origin",""),
            "spec_source": spec.get("Source",""),
            "spec_derivation": spec.get("Derivation",""),
            "status": status,
            "review_note": note
        })
    return results
