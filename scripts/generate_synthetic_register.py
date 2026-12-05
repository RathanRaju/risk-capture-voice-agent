"""Generate a synthetic Risk Register and Mitigation Register for the fictional Northbridge Rail Upgrade.

    python scripts/generate_synthetic_register.py               # dates relative to today
    python scripts/generate_synthetic_register.py --as-of 2026-11-08 --seed 42

Writes data/seed_risks.csv and data/seed_mitigations.csv. Quality is deliberately mixed (missing causes,
vague effects, "TBC" owners, overdue actions) so the quality KPIs have something to show.
Delete data/risk_register.db afterwards so the app reloads the new seed.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BRIDGES = ["Hillfoot Viaduct", "Bridge NB14", "Bridge NB22", "Westfield embankment", "Marsh Lane cutting"]
STATIONS = ["Northbridge station", "Eastgate station", "Kirkby Junction station"]
TRACKSIDE = ["Kirkby Junction", "Marsh Lane cutting", "Mill Road", "Westfield embankment", "the depot sidings"]
WATER = ["Carr Brook culvert", "Mill Road", "Westfield embankment"]

# (package, category, title, cause, event, effect, likelihood, cost, time, cost_gbp, delay_wks, mitigations, locations)
TEMPLATES = [
    ("CIV", "Construction", "Unexpected ground conditions at {loc}",
     "Limited ground investigation along the alignment at {loc}",
     "Softer ground or voids are found during piling",
     "Piling redesign adding 3 to 4 weeks to the structures programme and about £180k",
     3, 3, 3, 180000, 4, ["Commission additional boreholes before piling starts",
                          "Agree an alternative pile design with the designer in advance"], BRIDGES),
    ("CIV", "Design", "Late temporary works design approval for {loc}",
     "Temporary works designer is short of resource and category 3 checks are queued",
     "Temporary works check is not complete before the planned possession",
     "Deck lift moves to a later possession, delaying the structures milestone by 6 weeks",
     3, 2, 4, 40000, 6, ["Book category 3 checker capacity now", "Weekly temporary works tracker review"], BRIDGES),
    ("CIV", "Weather", "High winds stop crane lifts at {loc}",
     "Exposed location and a winter lift window",
     "Wind speeds exceed crane limits during the planned lift shift",
     "Lift aborted and possession wasted, losing about 1 week and £60k of standing time",
     3, 3, 2, 60000, 1, ["Plan a backup lift shift in the next possession", "Use site-specific wind forecasting"], BRIDGES),
    ("TRK", "Access and possessions", "Possession overrun on track renewals at {loc}",
     "Tight possession window with no float for plant breakdown",
     "Track renewal is not finished in time to hand back the line",
     "Late handback causes train delays and compensation payments of around £150k",
     2, 4, 2, 150000, 0, ["Hold standby plant on site", "Agree a go or no-go point in the possession plan"], TRACKSIDE),
    ("TRK", "Supply chain", "Late delivery of switch and crossing units",
     "Single supplier with a 26 week lead time and a full order book",
     "Switch and crossing units arrive after the planned installation possession",
     "Installation moves to the next available blockade, about 8 weeks later",
     3, 3, 4, 120000, 8, ["Place the order early with a delivery milestone", "Monthly supplier progress meetings"], None),
    ("TRK", "Health and safety", "Plant and people interface during night track work at {loc}",
     "Several road rail vehicles working in a confined worksite at night",
     "A worker is struck or nearly struck by moving plant",
     "Serious injury to a worker, a stop on site and an investigation",
     2, 3, 3, 50000, 2, ["Introduce exclusion zones and a plant marshal for every shift",
                         "Brief the plant interface plan at every pre-shift briefing"], TRACKSIDE),
    ("OLE", "Design", "OLE foundations clash with buried services at {loc}",
     "Utility records are incomplete along the cess",
     "Piled foundations clash with uncharted cables",
     "Foundations redesigned and repositioned, adding 3 weeks and £90k",
     4, 3, 3, 90000, 3, ["Run ground penetrating radar surveys before piling", "Trial holes at each foundation"], TRACKSIDE),
    ("OLE", "Supply chain", "Steel shortage for gantry fabrication",
     "National steel supply pressure and long mill lead times",
     "Gantry steel is not available for the fabrication slot",
     "Gantry installation slips by 6 to 10 weeks, pushing back energisation",
     3, 3, 4, 200000, 8, ["Secure steel early through the framework supplier", "Identify an alternative fabricator"], None),
    ("OLE", "Access and possessions", "Not enough isolations for wiring runs",
     "Isolations are shared with the track renewals programme",
     "Planned wiring shifts lose their isolations",
     "Wiring falls about 4 weeks behind programme",
     3, 2, 3, 30000, 4, ["Agree a joint isolation plan with the track team"], None),
    ("SIG", "Design", "Late interlocking data design",
     "Design changes from the station remodel arrive late",
     "Interlocking data is not ready for testing",
     "Testing and commissioning moves, threatening the entry into service date",
     3, 4, 5, 500000, 12, ["Freeze the station layout design", "Hold weekly design interface meetings"], None),
    ("SIG", "Construction", "Signalling testing overruns in the commissioning blockade",
     "Complex junction with many routes to test in one blockade",
     "Testing is not completed within the blockade",
     "Commissioning is deferred to the next blockade, about 3 months later, costing over £1m",
     2, 5, 5, 1200000, 13, ["Run a full test rehearsal off site", "Add contingency test shifts to the blockade"], None),
    ("SIG", "Supply chain", "Shortage of qualified signalling testers",
     "Industry wide demand for testers during the same period",
     "Not enough testers are available for the test plan",
     "Testing stretches by 2 to 3 weeks",
     3, 2, 3, 45000, 3, ["Book testers now through two suppliers"], None),
    ("STN", "Third party and stakeholders", "Noise complaints about night works at {loc}",
     "Homes close to the station and noisy night work",
     "The local authority issues a noise abatement notice",
     "Night working restricted, extending the station programme by 4 weeks",
     3, 2, 3, 35000, 4, ["Send resident letters before noisy shifts", "Use quieter plant and acoustic screens"], STATIONS),
    ("STN", "Design", "Lift specification change at {loc}",
     "Late change to the lift specification",
     "Lift shaft dimensions need redesign",
     "Footbridge works delayed by 3 weeks with £70k of redesign cost",
     2, 3, 3, 70000, 3, ["Freeze the lift specification at the next design review"], STATIONS),
    ("STN", "Health and safety", "Passengers interfacing with platform works at {loc}",
     "Station stays open during platform extension works",
     "A passenger enters the worksite or is injured by the works",
     "Injury to a member of the public, enforcement action and reputational damage",
     2, 3, 2, 100000, 1, ["Install full height hoarding and staffed gates", "Agree a station works plan with the operator"],
     STATIONS),
    ("DRN", "Environmental", "Contaminated spoil in drainage excavation at {loc}",
     "Historic industrial land use next to the railway",
     "Contaminated spoil is found during excavation",
     "Specialist disposal adding around £120k and 2 weeks",
     3, 3, 2, 120000, 2, ["Carry out soil sampling before excavation", "Line up a licensed disposal contractor"], WATER),
    ("DRN", "Weather", "Excavations flood at {loc}",
     "Prolonged winter rainfall and a high water table near the brook",
     "Excavations flood during drainage works",
     "Lost shifts and pumping costs, around 2 weeks and £40k",
     4, 2, 2, 40000, 2, ["Have pumps on standby", "Programme deep excavations outside the wettest months"], WATER),
    ("DRN", "Third party and stakeholders", "Environmental permit delay for the outfall at {loc}",
     "Permit application was submitted later than planned",
     "The flood risk activity permit is not granted in time",
     "Outfall works cannot start, delaying drainage completion by 6 weeks",
     3, 2, 4, 30000, 6, ["Chase the permit weekly with the regulator", "Resequence works to start upstream first"],
     WATER),
    ("UTL", "Utilities", "Gas main diversion delayed at {loc}",
     "The gas network operator has limited resource for diversion works",
     "The diversion is not completed before excavation starts",
     "Excavation is resequenced, causing about 4 weeks of delay",
     4, 3, 3, 80000, 4, ["Escalate through the utility liaison meeting", "Resequence works away from the gas main"],
     BRIDGES + STATIONS),
    ("UTL", "Utilities", "Utility strike during excavation at {loc}",
     "Incomplete and inaccurate utility records",
     "An excavator strikes a live cable or pipe",
     "Injury risk, loss of supply to neighbours and a site stop of several days",
     2, 3, 2, 60000, 1, ["Scan and hand dig within 500mm of services", "Permit to dig on every excavation"], TRACKSIDE),
    ("UTL", "Third party and stakeholders", "Telecoms cable diversion not booked in time",
     "The telecoms operator needs 20 weeks' notice for diversions",
     "The diversion is not booked in time",
     "Bridge works blocked for up to 8 weeks",
     3, 2, 4, 25000, 8, ["Book the diversion now and confirm the date in writing"], None),
    ("ACC", "Access and possessions", "Possession withdrawn at short notice",
     "Competing priority works elsewhere on the route",
     "A planned possession is withdrawn within 12 weeks of the date",
     "Planned works slip to the next available possession, about 4 weeks later",
     3, 3, 3, 90000, 4, ["Hold a list of reserve possessions", "Escalate through the access planning meeting"], None),
    ("ACC", "Third party and stakeholders", "Road closure not approved for crane access at {loc}",
     "The highways authority needs 3 months' notice for closures",
     "The temporary road closure is refused or delayed",
     "The crane lift cannot go ahead, delaying the bridge deck by 4 weeks",
     2, 2, 3, 20000, 4, ["Apply for the closure now", "Agree a diversion route with the council"], BRIDGES),
    ("ACC", "Commercial", "Overrun charges on possessions",
     "Repeated overruns on recent possessions",
     "The infrastructure manager charges for possession overruns",
     "Additional charges of around £80k",
     3, 3, 1, 80000, 0, ["Review lessons learned from the last three overruns"], None),
    ("DES", "Design", "Planning conditions not discharged for {loc}",
     "Backlog in the local authority planning team",
     "Planning conditions are not discharged before works start",
     "Station works cannot start, causing a 6 week delay",
     3, 2, 4, 30000, 6, ["Submit condition discharges early", "Hold a pre-application meeting with the council"],
     STATIONS),
    ("DES", "Environmental", "Bat roost found in structure at {loc}",
     "An old masonry structure with crevices suitable for roosting",
     "A bat roost is found during pre-works surveys",
     "Works paused until a licence is granted, potentially 3 months",
     2, 3, 5, 150000, 13, ["Commission bat surveys in the right season", "Prepare a licence application in advance"],
     BRIDGES),
    ("DES", "Design", "Design assurance comments not closed out",
     "A high volume of late design changes in this stage",
     "The design is not approved for construction on time",
     "Construction start delayed by 3 weeks",
     3, 2, 3, 40000, 3, ["Weekly comment close-out sessions with the checker"], None),
    ("COM", "Commercial", "Material price inflation above allowance",
     "Construction price inflation running above the budget assumption",
     "Material prices rise faster than the inflation allowance",
     "Cost overrun of around £600k against the target price",
     4, 4, 1, 600000, 0, ["Fix prices early with key suppliers", "Review the inflation allowance quarterly"], None),
    ("COM", "Commercial", "Compensation events not agreed on time",
     "A backlog of compensation event quotations",
     "Compensation events are not agreed within contract timescales",
     "Forecast uncertainty and disputed costs of around £400k",
     3, 4, 1, 400000, 0, ["Add a quantity surveyor to clear the backlog", "Weekly compensation event review"], None),
    ("COM", "Supply chain", "Key subcontractor goes into administration",
     "Financial pressure on smaller subcontractors",
     "A key subcontractor goes into administration",
     "Replacement procurement takes 6 to 8 weeks and costs about £250k more",
     2, 4, 4, 250000, 7, ["Run quarterly financial health checks on key subcontractors",
                          "Keep a pre-qualified alternative supplier"], None),
]

VAGUE_EFFECTS = ["Delays", "Cost and programme impact", "Impact on programme", "Issues on site"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--extra", type=int, default=18, help="extra risks reusing location templates")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    as_of = date.fromisoformat(args.as_of)
    project = json.loads((ROOT / "data" / "project.json").read_text(encoding="utf-8"))
    people = project["people"]

    def person_for(pkg, prefer_manager=True):
        pool = [p for p in people if p["package"] == pkg]
        managers = [p for p in pool if "Manager" in p["role"]]
        return rng.choice(managers if prefer_manager and managers and rng.random() < 0.7 else pool)["name"]

    # Build the list of risks: every template once, plus extra copies at other locations
    picks = [(t, None) for t in TEMPLATES]
    with_loc = [t for t in TEMPLATES if t[12]]
    for _ in range(args.extra):
        picks.append((rng.choice(with_loc), "again"))

    risks, mitigations = [], []
    used = {}
    for t, _ in picks:
        pkg, cat, title, cause, event, effect, lk, ci, ti, cost, delay, actions, locs = t
        if locs:
            remaining = [loc for loc in locs if loc not in used.get(title, set())] or locs
            loc = rng.choice(remaining)
            used.setdefault(title, set()).add(loc)
        else:
            if title in used:
                continue
            used[title] = {"x"}
            loc = ""
        fill = lambda s: s.replace("{loc}", loc)  # noqa: E731

        raised = as_of - timedelta(days=rng.randint(3, 270))
        prox = raised + timedelta(days=rng.randint(30, 300))
        jitter = lambda v: max(1, min(5, v + rng.choice([-1, 0, 0, 1])))  # noqa: E731
        r = {
            "title": fill(title), "package": pkg, "category": cat,
            "cause": fill(cause), "event": fill(event), "effect": fill(effect),
            "owner": person_for(pkg), "raised_by": person_for(pkg, prefer_manager=False),
            "raised_date": raised.isoformat(),
            "likelihood": jitter(lk), "cost_impact": jitter(ci), "time_impact": jitter(ti),
            "cost_exposure_gbp": cost, "delay_weeks": delay,
            "proximity_date": prox.isoformat(),
            "status": "Closed" if rng.random() < 0.1 else "Open",
            "source": "seed",
        }
        acts = [{"action": a, "owner": person_for(pkg), "due": raised + timedelta(days=rng.randint(14, 150))}
                for a in rng.sample(actions, k=rng.randint(1, len(actions)))]

        # Degrade quality for a share of the register, like a real one
        roll = rng.random()
        n_faults = 0 if roll < 0.45 else (rng.randint(1, 2) if roll < 0.75 else rng.randint(3, 5))
        faults = rng.sample(["cause", "effect", "owner", "proximity", "mitigation", "category", "event", "quant"],
                            k=n_faults)
        if "cause" in faults:
            r["cause"] = ""
        if "effect" in faults:
            r["effect"] = rng.choice(VAGUE_EFFECTS)
        if "owner" in faults:
            r["owner"] = rng.choice(["TBC", "Contractor", "Package team", ""])
        if "proximity" in faults:
            r["proximity_date"] = ""
        if "category" in faults:
            r["category"] = ""
        if "event" in faults:
            r["event"] = "Lack of " + r["cause"].split(" ", 1)[-1].lower() if r["cause"] else "Lack of resources"
        if "quant" in faults or "effect" in faults:
            r["cost_exposure_gbp"], r["delay_weeks"] = "", ""
        if "mitigation" in faults:
            acts = [] if rng.random() < 0.6 else [{"action": acts[0]["action"], "owner": "", "due": None}]
        risks.append((r, acts))

    risks.sort(key=lambda x: x[0]["raised_date"])
    for i, (r, acts) in enumerate(risks, start=1):
        r["risk_id"] = f"R-{i:04d}"
        prox = r["proximity_date"]
        r["early_warning_candidate"] = int(bool(prox) and r["status"] == "Open" and r["time_impact"] >= 3
                                           and 0 <= (date.fromisoformat(prox) - as_of).days <= 28)
        for a in acts:
            due = a["due"]
            status, done = "Open", ""
            if due and due < as_of and rng.random() < 0.6:
                status, done = "Complete", (due - timedelta(days=rng.randint(0, 10))).isoformat()
            mitigations.append({
                "action_id": f"A-{len(mitigations) + 1:04d}", "risk_id": r["risk_id"], "action": a["action"],
                "owner": a["owner"], "due_date": due.isoformat() if due else "", "status": status,
                "completed_date": done, "created_date": r["raised_date"],
            })

    risk_cols = ["risk_id", "title", "package", "category", "cause", "event", "effect", "owner", "raised_by",
                 "raised_date", "likelihood", "cost_impact", "time_impact", "cost_exposure_gbp", "delay_weeks",
                 "proximity_date", "status", "early_warning_candidate", "source"]
    with open(ROOT / "data" / "seed_risks.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=risk_cols)
        w.writeheader()
        w.writerows(r for r, _ in risks)
    with open(ROOT / "data" / "seed_mitigations.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(mitigations[0]))
        w.writeheader()
        w.writerows(mitigations)
    print(f"Wrote {len(risks)} risks and {len(mitigations)} mitigation actions (as of {as_of}).")


if __name__ == "__main__":
    main()
