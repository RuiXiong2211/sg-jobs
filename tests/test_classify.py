import pytest

from classify import company_name, is_blocked, level_of, region_of, role_of, salary_in, title_key

FX = {"SGD": 1.0, "USD": 0.75}


@pytest.mark.parametrize(("title", "role"), [
    ("Senior Software Engineer, HealthTech", "software"), ("Forward Deployed Engineer - Singapore", "fde"), ("Deployed Engineer (Singapore)", "fde"),
    ("Applied AI Engineer", "ai"), ("Applied AI Architect,Cybersecurity", "architect"), ("Sr. Solutions Architect", "architect"),
    ("Member of Technical Staff", "software"), ("Field Engineer, Commercial - Singapore", "architect"), ("Site Reliability Engineer", "other"), ("Backend Engineer - Model Training Infra", "software"),
    ("Product Manufacturing Engineer", None), ("Lakebase Sales Specialist", None), ("Senior Product Manager", None), ("Data Center Engineer", None),
    ("Finance Business Partner", "fpa"), ("Assistant Manager, Financial Planning & Analysis", "fpa"), ("Senior Financial Analyst", "analysis"),
    ("Accounts Payable Executive", "accounting"), ("Finance Manager", "general"), ("Tax Manager", "tax"), ("Credit Risk Analyst", "risk"),
    ("Vice President, Corporate Banking", "investment"), ("SAP FICO Consultant", "finsys"), ("Senior Software Engineer, Finance Systems", "software"),
    ("Financial Services Consultant", None), ("Quality Auditor", None),
])
def test_role(title, role):
    assert role_of(title) == role


@pytest.mark.parametrize(("title", "level"), [
    ("Software Engineer", "mid"), ("Member of Technical Staff", "mid"), ("Sr. Solutions Engineer", "senior"), ("Staff Software Engineer, Data", "lead"),
    ("Senior Engineering Manager", "manager"), ("Assistant Manager, Finance", "mid"), ("Vice President, Treasury", "senior"), ("Software Engineering Intern (Summer 2027)", "junior"), ("Internal Tools Engineer", "mid"),
])
def test_level(title, level):
    assert level_of(title) == level


@pytest.mark.parametrize(("location", "remote", "description", "region"), [
    ("Singapore", False, "", "singapore"), ("London; Singapore", False, "", "singapore"), ("Remote", False, "", "global"), ("Remote - APAC", False, "", "global"),
    ("US - Remote", False, "", "restricted"), ("Germany", True, "", "restricted"), ("San Francisco", False, "", None),
    ("United Kingdom", True, "This role is remote and can be executed globally.", "global"),
    ("Poland", True, "This role is remote and can be executed in any location in Poland.", "restricted"),
    ("United States", True, "This role is remote-first, so it can be executed from anywhere in the United States.", "restricted"),
    ("Remote; France", True, "This role is remote-first, so it can be executed from anywhere in Europe and the US East Coast.", "restricted"),
    ("Bengaluru, India", False, "In this job you will work with teams globally.", None),
    ("Argentina", False, "This role is remote, so it can be executed globally.", "global"),
    ("San Francisco", False, "We operate globally with customers worldwide.", None),
])
def test_region(location, remote, description, region):
    assert region_of(location, remote, description) == region


@pytest.mark.parametrize(("text", "expected"), [
    ("SGD 190,000 - 230,000 per year", (15833, 19167)), ("S$180k to S$240k", (15000, 20000)), ("Monthly S$10,000 – S$15,000", (10000, 15000)),
    ("$180,000 — $240,000 USD", (20000, 26667)), ("USD 90,000 - 180,000", (10000, 20000)), ("Raised $100 - $200 million", None), ("No pay here", None),
])
def test_salary(text, expected):
    assert salary_in(text, FX) == expected


def test_companies_and_blocking():
    assert company_name("GRABTAXI HOLDINGS PTE. LTD.", {"grabtaxi": "Grab"}) == "Grab"
    assert company_name("ACME SYSTEMS PTE. LTD.", {}) == "Acme Systems"
    assert is_blocked("GOVERNMENT TECHNOLOGY AGENCY Engineer", ["government technology agency"])
    assert title_key("Software Engineer, Ads - Singapore") == title_key("Software Engineer (Ads)")
