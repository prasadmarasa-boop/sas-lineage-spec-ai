from src.sas_parser import analyze_sas


def test_simple_data_step():
    """Test basic SAS parsing with function calls."""
    code = """
    data adsl;
      set sdtm.dm;
      trtsdt = input(rfxstdtc, yymmdd10.);
      keep usubjid trtsdt;
    run;
    """
    result = analyze_sas(code)
    assert result["final_dataset"] == "ADSL"
    assert len(result["sources"]) == 1
    assert result["sources"][0] == "SDTM.DM"
    
    # Find TRTSDT in variables
    trtsdt = next((v for v in result["variables"] if v["variable"] == "TRTSDT"), None)
    assert trtsdt is not None
    assert trtsdt["classification"] == "Derived"
    assert trtsdt["immediate_source"] == "RFXSTDTC"
    assert "RFXSTDTC" in trtsdt["ultimate_source"]
    # Ensure YYMMDD10 is not treated as a variable
    assert "YYMMDD" not in trtsdt["immediate_source"]


# ============================================================================
# Issue 1: Nested IF/DO logic
# ============================================================================

def test_nested_if_do_block():
    """Test that nested IF/DO/END blocks are parsed correctly.
    
    AGEGR1 should resolve only to AGE, not to any other variables.
    """
    code = """
    data derived;
      set dm(in=a);
      
      if not missing(age) then do;
          if age < 18 then agegr1 = "<18";
          else agegr1 = ">=18";
      end;
      
      keep agegr1;
    run;
    """
    result = analyze_sas(code)
    assert result["final_dataset"] == "DERIVED"
    
    agegr1 = next((v for v in result["variables"] if v["variable"] == "AGEGR1"), None)
    assert agegr1 is not None
    assert agegr1["classification"] == "Derived"
    assert agegr1["immediate_source"] == "AGE", f"Expected 'AGE', got '{agegr1['immediate_source']}'"
    assert "DM.AGE" in agegr1["ultimate_source"] or "DM" in agegr1["ultimate_source"], \
        f"Expected ultimate source to reference DM, got '{agegr1['ultimate_source']}'"
    # Verify derivation logic captures both branches
    assert "IF" in agegr1["derivation_logic"] and "ELSE" in agegr1["derivation_logic"]


# ============================================================================
# Issue 2: MERGE with KEEP= options
# ============================================================================

def test_merge_with_keep_options():
    """Test that KEEP= dataset options restrict which variables come from which dataset.
    
    STUDYID, AGE, SEX should resolve to DM only (not EX_TRT), because
    EX_TRT only has KEEP=USUBJID,EXSTDTC.
    """
    code = """
    data adsl;
        merge dm(in=a)
              ex_trt(in=b keep=usubjid exstdtc);
        by usubjid;
        
        studyid = studyid;
        age = age;
        sex = sex;
        
        keep studyid age sex;
    run;
    """
    result = analyze_sas(code)
    assert result["final_dataset"] == "ADSL"
    assert len(result["sources"]) == 2
    
    for var in ["STUDYID", "AGE", "SEX"]:
        v = next((vv for vv in result["variables"] if vv["variable"] == var), None)
        assert v is not None, f"Variable {var} not found"
        assert v["classification"] == "Assigned"
        
        # All should resolve to DM only, not to both DM and EX_TRT
        ultimate = v["ultimate_source"]
        # Should contain DM reference
        assert "DM" in ultimate, f"Expected DM in ultimate source for {var}, got '{ultimate}'"
        # Should NOT have multiple candidates (no pipe with different datasets)
        # Check that EX_TRT is not in the source
        has_ex_trt = "EX_TRT" in ultimate
        assert not has_ex_trt, f"Expected {var} to NOT reference EX_TRT, but got '{ultimate}'"


# ============================================================================
# Issue 3: Function calls (already working, but ensure preserved)
# ============================================================================

def test_function_call_formats_ignored():
    """Test that SAS format specifications like YYMMDD10. are not treated as variables."""
    code = """
    data adsl;
      set dm;
      trtsdt = input(rfxstdtc, yymmdd10.);
      enddt = input(rfendtc, e8601da.);
      keep trtsdt enddt;
    run;
    """
    result = analyze_sas(code)
    
    # TRTSDT should depend only on RFXSTDTC
    trtsdt = next((v for v in result["variables"] if v["variable"] == "TRTSDT"), None)
    assert trtsdt is not None
    assert trtsdt["immediate_source"] == "RFXSTDTC"
    assert "YYMMDD" not in trtsdt["immediate_source"]
    assert "YYMMDD" not in trtsdt["derivation_logic"]
    
    # ENDDT should depend only on RFENDTC
    enddt = next((v for v in result["variables"] if v["variable"] == "ENDDT"), None)
    assert enddt is not None
    assert enddt["immediate_source"] == "RFENDTC"
    assert "E8601DA" not in enddt["immediate_source"]


# ============================================================================
# Issue 4: Merge indicator lineage
# ============================================================================

def test_merge_indicator_lineage():
    """Test that merge indicators (IN= variables) are traced back to their source datasets.
    
    For: IF B THEN SAFFL="Y"; ELSE SAFFL="N";
    Expected: SAFFL should resolve to the dataset associated with indicator B.
    """
    code = """
    data adsl;
        merge dm(in=a)
              ex(in=b);
        by usubjid;
        
        if b then saffl = "Y";
        else saffl = "N";
        
        keep saffl;
    run;
    """
    result = analyze_sas(code)
    assert result["final_dataset"] == "ADSL"
    
    saffl = next((v for v in result["variables"] if v["variable"] == "SAFFL"), None)
    assert saffl is not None
    assert saffl["classification"] == "Derived"
    assert saffl["immediate_source"] == "B", f"Expected 'B', got '{saffl['immediate_source']}'"
    
    # The ultimate source should trace B back to EX dataset
    ultimate = saffl["ultimate_source"]
    assert "EX" in ultimate, f"Expected ultimate source to reference EX, got '{ultimate}'"
    assert "EX" in ultimate and "->" in ultimate, \
        f"Expected merge indicator lineage with ->, got '{ultimate}'"


# ============================================================================
# Issue 5: Conservative parsing with confidence levels
# ============================================================================

def test_conservative_parsing_ambiguous_carry_forward():
    """Test that when source ownership is ambiguous, parser returns all candidates with low confidence."""
    code = """
    data adsl;
        merge dm
              ex;
        by usubjid;
        
        /* USUBJID is in both DM and EX, so ambiguous */
        usubjid = usubjid;
        
        keep usubjid;
    run;
    """
    result = analyze_sas(code)
    
    usubjid = next((v for v in result["variables"] if v["variable"] == "USUBJID"), None)
    assert usubjid is not None
    
    # Should have multiple candidates in ultimate source (DM and EX both possible)
    ultimate = usubjid["ultimate_source"]
    # With multiple candidates, should have pipe separator
    if "|" in ultimate:
        # Multiple candidates, confidence should be lower
        assert usubjid["confidence"] == "Medium" or usubjid["confidence"] == "Low"
    
    # Should contain both datasets
    assert "DM" in ultimate
    assert "EX" in ultimate


def test_constant_derivation():
    """Test that constant assignments are classified correctly."""
    code = """
    data adsl;
      set dm;
      cohort = "SAFETY";
      arm = 1;
      keep cohort arm;
    run;
    """
    result = analyze_sas(code)
    
    cohort = next((v for v in result["variables"] if v["variable"] == "COHORT"), None)
    assert cohort is not None
    assert cohort["classification"] == "Constant"
    assert cohort["immediate_source"] == ""
    assert cohort["confidence"] in ["High", "Medium"]
    
    arm = next((v for v in result["variables"] if v["variable"] == "ARM"), None)
    assert arm is not None
    assert arm["classification"] == "Constant"
    assert arm["immediate_source"] == ""


# ============================================================================
# Bonus: Complex nested scenario
# ============================================================================

def test_complex_nested_logic_isolation():
    """Test that variables from different nested blocks don't cross-contaminate.
    
    AGE_FLAG and HEIGHT_FLAG should not depend on each other,
    even though they're in adjacent IF blocks.
    """
    code = """
    data adsl;
      set dm;
      
      if not missing(age) then do;
          if age >= 18 then age_flag = 1;
          else age_flag = 0;
      end;
      
      if not missing(height) then do;
          if height > 150 then height_flag = 1;
          else height_flag = 0;
      end;
      
      keep age_flag height_flag;
    run;
    """
    result = analyze_sas(code)
    
    age_flag = next((v for v in result["variables"] if v["variable"] == "AGE_FLAG"), None)
    assert age_flag is not None
    assert age_flag["immediate_source"] == "AGE"
    assert "HEIGHT" not in age_flag["immediate_source"]
    
    height_flag = next((v for v in result["variables"] if v["variable"] == "HEIGHT_FLAG"), None)
    assert height_flag is not None
    assert height_flag["immediate_source"] == "HEIGHT"
    assert "AGE" not in height_flag["immediate_source"]


# ============================================================================
# INTEGRATION TEST: Read and validate real sample file
# ============================================================================

def test_integration_sample_adsl():
    """Integration test: read sample/sample_adsl.sas and validate complete output.
    
    This tests the real-world SAS file with multiple DATA steps, complex logic,
    and merges with KEEP= options.
    """
    import os
    sample_path = os.path.join(os.path.dirname(__file__), "..", "sample", "sample_adsl.sas")
    
    with open(sample_path, "r") as f:
        code = f.read()
    
    result = analyze_sas(code)
    assert result["final_dataset"] == "ADSL"
    
    # Build a lookup dict for easier testing
    var_map = {v["variable"]: v for v in result["variables"]}
    
    # ========================================================================
    # Test AGEGR1: The critical test case with nested IF/DO/END
    # ========================================================================
    agegr1 = var_map.get("AGEGR1")
    assert agegr1 is not None, "AGEGR1 not found in variables"
    assert agegr1["classification"] == "Derived"
    assert agegr1["immediate_source"] == "AGE", \
        f"Expected 'AGE', got '{agegr1['immediate_source']}'"
    assert "DM.AGE" in agegr1["ultimate_source"], \
        f"Expected DM.AGE in ultimate source, got '{agegr1['ultimate_source']}'"
    
    # Verify derivation logic does NOT contain unrelated variables
    derivation = agegr1["derivation_logic"].upper()
    # Check for complete patterns (not substrings)
    import re
    bad_patterns = [
        r"\bSTUDYID\b",  # Word boundaries to avoid substring matches
        r"\bUSUBJID\b",
        r"\bSEX\b",
        r"\bTRTSDT\b",
        r"\bIF\s+A\b"    # IF A as a standalone statement/condition
    ]
    for pattern in bad_patterns:
        assert not re.search(pattern, derivation), \
            f"Derivation logic should not contain '{pattern}', but got: {agegr1['derivation_logic']}"
    
    # Verify derivation logic DOES contain the actual assignment
    assert "AGE" in derivation, "Derivation should reference AGE"
    assert "AGEGR1" in derivation, "Derivation should reference AGEGR1"
    
    # ========================================================================
    # Test SAFFL: Merge indicator lineage
    # ========================================================================
    saffl = var_map.get("SAFFL")
    assert saffl is not None, "SAFFL not found in variables"
    assert saffl["classification"] == "Derived"
    assert saffl["immediate_source"] == "B", \
        f"Expected 'B', got '{saffl['immediate_source']}'"
    assert "EX" in saffl["ultimate_source"], \
        f"Expected EX in ultimate source, got '{saffl['ultimate_source']}'"
    
    # ========================================================================
    # Test simple carry-forward variables
    # ========================================================================
    
    # STUDYID: should come from DM only (EX_TRT doesn't have it via KEEP=)
    studyid = var_map.get("STUDYID")
    assert studyid is not None
    assert studyid["classification"] == "Assigned"
    assert "DM" in studyid["ultimate_source"], \
        f"Expected DM in ultimate source for STUDYID, got '{studyid['ultimate_source']}'"
    assert "EX" not in studyid["ultimate_source"], \
        f"STUDYID should not come from EX, but got '{studyid['ultimate_source']}'"
    
    # AGE: should come from DM only
    age = var_map.get("AGE")
    assert age is not None
    assert age["classification"] == "Assigned"
    assert "DM.AGE" in age["ultimate_source"], \
        f"Expected DM.AGE, got '{age['ultimate_source']}'"
    
    # SEX: should come from DM only
    sex = var_map.get("SEX")
    assert sex is not None
    assert sex["classification"] == "Assigned"
    assert "DM.SEX" in sex["ultimate_source"], \
        f"Expected DM.SEX, got '{sex['ultimate_source']}'"
    
    # ========================================================================
    # Test derived variable with function
    # ========================================================================
    trtsdt = var_map.get("TRTSDT")
    assert trtsdt is not None
    assert trtsdt["classification"] == "Derived"
    assert trtsdt["immediate_source"] == "RFXSTDTC", \
        f"Expected 'RFXSTDTC', got '{trtsdt['immediate_source']}'"
    assert "RFXSTDTC" in trtsdt["ultimate_source"], \
        f"Expected RFXSTDTC in source, got '{trtsdt['ultimate_source']}'"
    # Format specs should not be in the immediate source
    assert "YYMMDD" not in trtsdt["immediate_source"]
    
    # ========================================================================
    # Test USUBJID: ambiguous case (in both DM and EX_TRT)
    # ========================================================================
    usubjid = var_map.get("USUBJID")
    assert usubjid is not None
    assert usubjid["classification"] == "Assigned"
    # Should have multiple candidates since it's in both datasets
    assert "|" in usubjid["ultimate_source"] or "DM" in usubjid["ultimate_source"]
