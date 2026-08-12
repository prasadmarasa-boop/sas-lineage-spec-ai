
import re
from dataclasses import dataclass, asdict
from typing import Dict, List, Set, Tuple, Optional

@dataclass
class VariableLineage:
    variable: str
    classification: str
    immediate_source: str = ""
    ultimate_source: str = ""
    derivation_logic: str = ""
    confidence: str = "High"
    def to_dict(self):
        return asdict(self)

FUNCTIONS = {
    "input","put","ifn","ifc","cat","cats","catt","catx","coalesce","coalescec",
    "substr","scan","strip","trim","left","right","compress","upcase","lowcase",
    "missing","sum","mean","min","max","round","int","datepart","timepart"
}
KEYWORDS = {
    "if","then","else","do","end","not","and","or","in","first","last","where",
    "by","keep","drop","rename","format","informat","length","label","retain"
}

def strip_comments(code):
    code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
    code = re.sub(r"(?m)^\s*\*.*?;\s*$", "", code)
    return code

def split_clause(text):
    out, buf, depth = [], [], 0
    for ch in text.strip():
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        if ch.isspace() and depth == 0:
            if buf:
                out.append("".join(buf)); buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf))
    return out

def parse_token(token):
    """Parse dataset reference with optional IN= and KEEP= options.
    
    Examples:
        "sdtm.dm" -> ("SDTM.DM", {})
        "dm(in=a)" -> ("DM", {"in": "A"})
        "dm(keep=studyid age)" -> ("DM", {"keep": ["STUDYID", "AGE"]})
        "dm(in=a keep=studyid)" -> ("DM", {"in": "A", "keep": ["STUDYID"]})
    """
    m = re.match(r"^([A-Za-z_][\w.]*)\s*(?:\((.*?)\))?$", token.strip(), re.S)
    if not m:
        return token.upper(), {}
    ds = m.group(1).upper()
    opts = m.group(2) or ""
    d = {}
    
    # Extract IN= option
    x = re.search(r"\bin\s*=\s*([A-Za-z_]\w*)", opts, re.I)
    if x:
        d["in"] = x.group(1).upper()
    
    # Extract KEEP= option (can be space or comma separated)
    k = re.search(r"\bkeep\s*=\s*([^)]+?)(?:\s|$)", opts, re.I)
    if k:
        keep_vars = re.findall(r"\b[A-Za-z_]\w*\b", k.group(1))
        d["keep"] = [v.upper() for v in keep_vars]
    
    return ds, d

def parse_steps(code):
    """Parse DATA steps and extract structure: inputs, aliases, keep lists, and body.
    
    Returns:
        steps: dict mapping dataset name to {"body", "inputs", "aliases", "keep", "dataset_keeps"}
        order: list of dataset names in order of definition
    """
    clean = strip_comments(code)
    steps, order = {}, []
    for m in re.finditer(r"\bdata\s+([A-Za-z_][\w.]*)\s*;(.*?)(?=\brun\s*;)", clean, re.I|re.S):
        out = m.group(1).upper()
        body = m.group(2)
        inputs, aliases, dataset_keeps = [], {}, {}
        
        # Parse SET/MERGE statements to extract input datasets and their options
        for kw in ("set","merge"):
            for im in re.finditer(rf"\b{kw}\s+([^;]+);", body, re.I|re.S):
                for tok in split_clause(im.group(1)):
                    ds, opts = parse_token(tok)
                    inputs.append(ds)
                    if "in" in opts:
                        aliases[opts["in"]] = ds
                    # Store KEEP= option per dataset
                    if "keep" in opts:
                        dataset_keeps[ds] = set(opts["keep"])
        
        # Parse step-level KEEP statement (applies to output dataset)
        km = list(re.finditer(r"\bkeep\s+([^;]+);", body, re.I))
        keep = [x.upper() for x in re.findall(r"\b[A-Za-z_]\w*\b", km[-1].group(1))] if km else []
        
        steps[out] = {
            "body": body,
            "inputs": list(dict.fromkeys(inputs)),
            "aliases": aliases,
            "keep": keep,
            "dataset_keeps": dataset_keeps  # New: KEEP= options per input dataset
        }
        order.append(out)
    return steps, order

def identifiers(expr):
    expr = re.sub(r"'[^']*'|\"[^\"]*\"", " ", expr)
    expr = re.sub(
        r"\b(?:best|comma|date|datetime|time|yymmdd|mmddyy|ddmmyy|e8601da|e8601dt|is8601da|is8601dt)\d*(?:\.\d*)?\b",
        " ", expr, flags=re.I
    )
    names = re.findall(r"\b[A-Za-z_]\w*\b", expr)
    out = []
    for n in names:
        low = n.lower()
        if low in FUNCTIONS or low in KEYWORDS:
            continue
        out.append(n.upper())
    return list(dict.fromkeys(out))

def parse_statements(body: str) -> Dict[str, List[Tuple[str, str, str, List[str]]]]:
    """Parse assignment statements in body, handling nested IF/DO/END blocks.
    
    Returns dict mapping variable name to list of (kind, condition, rhs, identifiers_in_rhs).
    
    Handles:
    - Simple: VAR = expr;
    - If/Then: IF cond THEN VAR = expr;
    - If/Then/Else: IF cond THEN VAR = expr; ELSE VAR = expr2;
    - Nested: IF x THEN DO; ... VAR = expr; END;
    
    KEY FIX: Condition patterns use [^;]+? to prevent matching across statement boundaries
    """
    out = {}
    
    # 1. Find IF statements with nested DO blocks (case-insensitive)
    # Pattern: IF condition THEN DO; ... END;
    # CRITICAL: Use [^;]+? instead of .+? to prevent condition from spanning multiple statements
    do_pattern = r"(?i)IF\s+([^;]+?)\s+THEN\s+DO\s*;(.*?)END\s*;?"
    for m in re.finditer(do_pattern, body, re.DOTALL):
        condition = m.group(1).strip()
        do_block = m.group(2).strip()
        
        # Extract variables from the condition
        condition_vars = identifiers(condition)
        
        # Recursively parse the DO block content
        nested = parse_statements(do_block)
        for var, recs in nested.items():
            for kind, _, rhs, ids in recs:
                # Combine identifiers from RHS and from condition
                combined_ids = list(dict.fromkeys(ids + condition_vars))
                # Wrap with IF context, keeping the outer condition
                out.setdefault(var, []).append(("if", condition, rhs, combined_ids))
    
    # 2. Find IF...THEN with simple assignment (no DO)
    # Pattern: IF condition THEN VAR = expr;
    # CRITICAL: Use [^;]+? instead of .+? to prevent condition from spanning multiple statements
    simple_if_pattern = r"(?i)IF\s+([^;]+?)\s+THEN\s+([A-Z_]\w*)\s*=\s*(.+?);"
    for m in re.finditer(simple_if_pattern, body):
        condition = m.group(1).strip()
        var = m.group(2).upper()
        rhs = m.group(3).strip()
        out.setdefault(var, []).append(("if", condition, rhs, identifiers(rhs)))
    
    # 3. Find ELSE with simple assignment
    # Pattern: ELSE VAR = expr;
    else_pattern = r"(?i)ELSE\s+([A-Z_]\w*)\s*=\s*(.+?);"
    for m in re.finditer(else_pattern, body):
        var = m.group(1).upper()
        rhs = m.group(2).strip()
        out.setdefault(var, []).append(("else", "", rhs, identifiers(rhs)))
    
    # 4. Find simple assignments (not in IF/THEN context)
    # These are lines like "VAR = expr;" that don't follow THEN/ELSE
    simple_pattern = r"(?i)^\s*([A-Z_]\w*)\s*=\s*(.+?);\s*$"
    for m in re.finditer(simple_pattern, body, re.MULTILINE):
        var = m.group(1).upper()
        rhs = m.group(2).strip()
        # Check it's not part of an IF statement by looking backward
        line_start = m.start()
        context_before = body[max(0, line_start-100):line_start]
        # Count unclosed THEN keywords (simple heuristic)
        then_count = len(re.findall(r"(?i)\bTHEN\b", context_before))
        semi_count = context_before.count(";")
        if then_count > semi_count:
            # Likely part of IF statement, skip
            continue
        out.setdefault(var, []).append(("simple", "", rhs, identifiers(rhs)))
    
    return out

def terminal_dataset(ds, steps, seen=None):
    seen = seen or set()
    if ds in seen:
        return ds
    seen.add(ds)
    st = steps.get(ds)
    if not st or not st["inputs"]:
        return ds
    return " + ".join(terminal_dataset(x, steps, seen.copy()) for x in st["inputs"])

def can_dataset_contain_var(ds: str, var: str, steps: Dict, parent_ds: str = None) -> bool:
    """Check if a dataset can contain a variable based on KEEP=/DROP= options.
    
    Args:
        ds: The input dataset to check
        var: The variable to look for
        steps: All parsed steps
        parent_ds: The dataset that is pulling from ds (for looking up KEEP= options)
    
    Returns:
        True if definitely can contain var
        False if definitely cannot (due to KEEP= restricting it)
    """
    if parent_ds is None:
        return True  # No parent context, assume it can contain it
    
    parent_st = steps.get(parent_ds)
    if not parent_st:
        return True
    
    # Check if parent dataset has KEEP= option on this input dataset
    if ds in parent_st.get("dataset_keeps", {}):
        keeps = parent_st["dataset_keeps"][ds]
        return var in keeps
    
    # Otherwise assume it can contain the variable
    return True

def resolve_ref(current_ds, ref, steps, depth=0):
    """Resolve a reference to a variable back to ultimate source(s).
    
    Handles:
    - Merge indicators (e.g., IF B THEN SAFFL="Y")
    - Variables from specific input datasets
    - Respects KEEP= options to eliminate impossible sources
    
    Returns: Ultimate source(s) as string, potentially with multiple candidates
    """
    if depth > 10:  # Prevent infinite recursion
        return f"{current_ds}.{ref}"
    
    st = steps.get(current_ds)
    if not st:
        return f"{current_ds}.{ref}"
    
    # Check if this is a merge indicator
    if ref in st["aliases"]:
        ds = st["aliases"][ref]
        return f"{ds} -> {terminal_dataset(ds, steps)}"
    
    # Check if variable is assigned in current dataset
    recs = parse_statements(st["body"]).get(ref, [])
    
    if recs and not all(r[0] == "simple" and r[2].upper() == ref for r in recs):
        # Variable is derived in this dataset, need to resolve its dependencies
        refs = []
        for kind, cond, rhs, ids in recs:
            refs += [x for x in ids if x != ref]
        
        if refs:
            # Resolve each dependency
            results = []
            for x in dict.fromkeys(refs):
                result = resolve_ref(current_ds, x, steps, depth + 1)
                results.append(result)
            
            # Combine results, preferring single source with high confidence
            unique_results = list(dict.fromkeys(results))
            return " | ".join(unique_results) if len(unique_results) > 1 else unique_results[0] if unique_results else f"{current_ds}.{ref}"
        else:
            # Constant or literal
            return ""
    
    # Variable is not explicitly assigned here, check if it's carried from inputs
    # Filter to only datasets that could contain this variable (respect KEEP=)
    candidates = []
    for ds in st["inputs"]:
        if can_dataset_contain_var(ds, ref, steps, current_ds):
            candidates.append(ds)
    
    if not candidates:
        # No candidates found - variable doesn't exist in any allowable input
        return f"{current_ds}.{ref}"
    
    # Resolve from all candidates
    results = []
    for ds in candidates:
        if ds in steps:
            result = resolve_carried(ds, ref, steps, depth + 1)
        else:
            result = f"{ds}.{ref}"
        results.append(result)
    
    # Remove duplicates while preserving order
    unique = list(dict.fromkeys(results))
    return " | ".join(unique) if len(unique) > 1 else (unique[0] if unique else f"{current_ds}.{ref}")

def resolve_carried(ds, var, steps, depth=0):
    """Resolve a carried (pass-through) variable back to its ultimate source.
    
    A variable is 'carried' if it's not explicitly assigned in the current dataset.
    Traces back through input datasets respecting KEEP= options.
    """
    if depth > 10:  # Prevent infinite recursion
        return f"{ds}.{var}"
    
    st = steps.get(ds)
    if not st:
        return f"{ds}.{var}"
    
    recs = parse_statements(st["body"]).get(var, [])
    
    # Check if variable is explicitly assigned (and it's not a simple carry-forward)
    if recs and not all(r[0] == "simple" and r[2].upper() == var for r in recs):
        # Variable has a real assignment, resolve its sources
        refs = []
        for r in recs:
            refs += [x for x in r[3] if x != var]
        
        if refs:
            results = []
            for x in dict.fromkeys(refs):
                results.append(resolve_ref(ds, x, steps, depth + 1))
            unique = list(dict.fromkeys(results))
            return " | ".join(unique) if len(unique) > 1 else (unique[0] if unique else ds)
        else:
            return ds
    
    # Variable is carried, trace back through inputs
    candidates = []
    for inp in st["inputs"]:
        if can_dataset_contain_var(inp, var, steps, ds):
            candidates.append(inp)
    
    if not candidates:
        # No candidates - variable doesn't exist in inputs
        return f"{ds}.{var}"
    
    results = []
    for inp in candidates:
        if inp in steps:
            result = resolve_carried(inp, var, steps, depth + 1)
        else:
            result = f"{inp}.{var}"
        results.append(result)
    
    unique = list(dict.fromkeys(results))
    return " | ".join(unique) if len(unique) > 1 else (unique[0] if unique else f"{ds}.{var}")

def analyze_sas(code):
    """Analyze SAS code and extract variable lineage.
    
    Returns:
        dict with keys:
            - final_dataset: name of last DATA step output
            - sources: list of input datasets to final dataset
            - variables: list of VariableLineage dicts
            - warnings: list of warning messages
    """
    steps, order = parse_steps(code)
    if not order:
        return {"final_dataset": None, "sources": [], "variables": [], "warnings": ["No DATA step found."]}
    
    final = order[-1]
    st = steps[final]
    
    # Use improved parse_statements for better nested block handling
    recmap = parse_statements(st["body"])
    vars_ = st["keep"] or list(recmap)
    rows = []
    
    for var in vars_:
        recs = recmap.get(var, [])
        
        if not recs:
            # Variable not assigned, must be carried from input
            ultimate = resolve_carried(final, var, steps)
            confidence = "Medium" if "|" in ultimate else "High"
            rows.append(VariableLineage(
                var, "Assigned", var, ultimate,
                "Carried from input dataset.", confidence
            ).to_dict())
            continue
        
        # Check if all records are simple carry-forwards (X = X)
        if all(r[0] == "simple" and r[2].upper() == var for r in recs):
            ultimate = resolve_carried(final, var, steps)
            confidence = "Medium" if "|" in ultimate else "High"
            rows.append(VariableLineage(
                var, "Assigned", var, ultimate,
                "Direct carry-forward", confidence
            ).to_dict())
            continue
        
        # Variable has real derivation logic
        refs, logic = [], []
        merge_indicator_found = False
        
        for kind, cond, rhs, ids in recs:
            # Check if this record depends on a merge indicator
            # Check both the RHS identifiers AND the condition
            for id_ in ids:
                if id_ in st["aliases"]:
                    merge_indicator_found = True
                    break
            
            # Also check if condition itself is a merge indicator
            if cond:
                cond_vars = identifiers(cond)
                for cv in cond_vars:
                    if cv in st["aliases"]:
                        merge_indicator_found = True
                        # Add merge indicator to refs so it gets traced
                        refs.append(cv)
                        break
            
            # Extract identifiers from RHS (excluding the variable itself)
            refs += [x for x in ids if x != var]
            
            if kind == "if":
                logic.append(f"IF {cond} THEN {var} = {rhs}")
            elif kind == "else":
                logic.append(f"ELSE {var} = {rhs}")
            else:
                logic.append(f"{var} = {rhs}")
        
        refs = list(dict.fromkeys(refs))
        immediate = ", ".join(refs)
        
        # Resolve each reference to ultimate source
        ultimate_sources = []
        for x in refs:
            ultimate_sources.append(resolve_ref(final, x, steps))
        
        ultimate = " | ".join(dict.fromkeys(ultimate_sources)) if ultimate_sources else ""
        
        # Confidence scoring: lower if multiple candidates, higher if merge indicators or KEEP= used
        confidence = "High"
        if "|" in ultimate:
            confidence = "Low"  # Multiple candidates, uncertain ownership
        elif merge_indicator_found:
            confidence = "High"  # Merge indicators give us clear lineage
        
        rows.append(VariableLineage(
            var, "Derived" if refs else "Constant",
            immediate, ultimate,
            "; ".join(logic), confidence
        ).to_dict())
    
    return {"final_dataset": final, "sources": st["inputs"], "variables": rows, "warnings": []}
