"""Template catalog: the document types Grimoire can write, with their structure and writing instructions."""

from dataclasses import dataclass, field

# Default (fictional) names. An admin can change them in Admin > Settings; the instructions below use the
# markers ORG_MARKER and CLINIC_MARKER, which with_names() fills in with the names currently set.
ORGANISATION_NAME = "Grimoire Pte Ltd"
CLINIC_NAME = "Grimoire Medical Clinic"
ORG_MARKER = "<<ORGANISATION>>"
CLINIC_MARKER = "<<CLINIC>>"

# Legal templates must carry this exact sentence; code checks for it (see required_patterns).
LEGAL_DISCLAIMER = (
    "This is a draft prepared with AI assistance and is not legal advice. "
    "It must be reviewed by a qualified lawyer before signing."
)
LEGAL_DISCLAIMER_PATTERN = r"not legal advice"

# Shared rule for every template that names people, money or dates.
NO_GUESSING = "Never guess names, amounts, dates or contact details: use [TO BE CONFIRMED: ...] for anything not given."


@dataclass(frozen=True)
class Template:
    """One document type: what it is for, its required headings and extra writing instructions."""

    id: str
    name: str
    category: str
    description: str
    instructions: str
    required_headings: list[str] = field(default_factory=list)
    # Regular expressions the English version must contain (e.g. a salutation in a letter).
    required_patterns: list[str] = field(default_factory=list)
    # The minimum facts needed before drafting; the planner asks only for these (other gaps become placeholders).
    ready_when: str = ""


TEMPLATES: list[Template] = [
    Template(
        id="leave_request",
        name="Leave Request",
        category="HR",
        description="An employee's request for annual, medical, compassionate or other leave.",
        instructions=(
            "Write a leave request form addressed to the employee's manager.\n"
            "- 'Employee Details': name, employee ID, department and position ([TO BE CONFIRMED] for any not given).\n"
            "- 'Reason': one or two sentences, only as given; for personal matters 'Personal reasons' is enough.\n"
            "- Include a table in 'Leave Details' with: leave type, start date, end date, number of working days, and whether it is a half day.\n"
            "- Do not count working days yourself. If the number of days is not given, write [TO BE CONFIRMED: number of working days].\n"
            "- 'Work Coverage' states who covers urgent work and how to reach the employee, if given.\n"
            "- End with an 'Approval' section with the lines 'Decision:', 'Name:', 'Signature:' and 'Date:', left empty."
        ),
        required_headings=["Employee Details", "Leave Details", "Reason", "Work Coverage", "Approval"],
        ready_when="the leave dates or the number of days.",
    ),
    Template(
        id="formal_letter",
        name="Formal Letter",
        category="General office",
        description="A formal business letter to an external party (client, supplier, authority).",
        instructions=(
            "Write a formal business letter from <<ORGANISATION>>.\n"
            "- Do not write <<ORGANISATION>>'s own address: the company letterhead provides it.\n"
            "- After the title, give today's date exactly as stated at the top of these instructions.\n"
            "- Then the recipient's name, title, organisation and address. Use [TO BE CONFIRMED: ...] for any part the user did not give.\n"
            "- Mention only dates the user gave (for example a delivery date); never guess one.\n"
            "- Add a bold subject line beginning 'Re:'.\n"
            "- Use 'Dear <name>,' with 'Yours sincerely,' or 'Dear Sir/Madam,' with 'Yours faithfully,'.\n"
            "- Keep it to three to five short paragraphs, then the sender's name and job title."
        ),
        required_patterns=[r"(?m)^\**Dear ", r"Yours (sincerely|faithfully)"],
        ready_when="who it is to and what it is about.",
    ),
    Template(
        id="meeting_minutes",
        name="Meeting Minutes",
        category="General office",
        description="Formal minutes of a meeting, often written from rough notes or a transcript.",
        instructions=(
            "Turn the user's notes into formal minutes, even if the notes are messy or incomplete.\n"
            "- 'Meeting Details': date, time, venue and chairperson. Write [TO BE CONFIRMED: venue] (etc.) for any not stated.\n"
            "- 'Attendees': list who was present and who was absent, exactly as stated. Do not add reasons for absence.\n"
            "- 'Discussion': one short numbered item per topic with the key points and decisions.\n"
            "- 'Action Items': a table with columns No., Action, Owner, Deadline. "
            "Only give a deadline that the notes state; otherwise write [TO BE CONFIRMED: deadline].\n"
            "- 'Next Meeting': date and time if mentioned, taken from the calendar."
        ),
        required_headings=["Meeting Details", "Attendees", "Discussion", "Action Items", "Next Meeting"],
        ready_when="some notes on what was discussed.",
    ),
    # ---------------------------------------------------------------- general office
    Template(
        id="memo",
        name="Internal Memo",
        category="General office",
        description="A short internal memo or announcement to staff or a department.",
        instructions=(
            "Write a concise internal memo.\n"
            "- 'Memo Details': a short list with To, From, Date (today) and Subject.\n"
            "- 'Purpose': one or two sentences on why the memo is being sent.\n"
            "- 'Details': the key information, using a bulleted list where it helps.\n"
            "- 'Action Required': what readers must do and by when; write 'No action required.' if none.\n"
            f"- {NO_GUESSING}"
        ),
        required_headings=["Memo Details", "Purpose", "Details", "Action Required"],
        ready_when="the subject and the key message.",
    ),
    Template(
        id="business_report",
        name="Business Report",
        category="General office",
        description="A report that summarises findings, data or progress and makes recommendations.",
        instructions=(
            "Write a structured business report from the information given.\n"
            "- 'Executive Summary': three to five sentences covering the purpose, main findings and recommendation.\n"
            "- 'Background': why the report was written and its scope.\n"
            "- 'Findings': numbered points; put figures in a table where there are several. Use only figures the user gave and do not calculate new ones.\n"
            "- 'Recommendations': numbered, each one specific and actionable.\n"
            "- 'Next Steps': who does what next, with owners and dates only if given."
        ),
        required_headings=["Executive Summary", "Background", "Findings", "Recommendations", "Next Steps"],
        ready_when="the topic and some findings or data.",
    ),
    Template(
        id="project_proposal",
        name="Project Proposal",
        category="General office",
        description="A proposal seeking approval or funding for a project.",
        instructions=(
            "Write a persuasive but factual project proposal.\n"
            "- 'Overview': the project in two or three sentences, naming the sponsor, project lead and vendor if given.\n"
            "- 'Problem Statement': the problem or opportunity it addresses, with the figures the user gave.\n"
            "- 'Objectives and Benefits': a numbered list of the aims and benefits the user stated. Never invent targets, "
            "percentages, time frames or other figures to make them measurable.\n"
            "- 'Scope': what is included and what is excluded.\n"
            "- 'Timeline': a table of phases with dates only if the user gave them.\n"
            "- 'Budget': a table of items and amounts in SGD, exactly as given (for example 'SGD 420.00 per user per year "
            "for 30 users'). Never multiply, add up or work out percentages; write [TO BE CONFIRMED: total] for a total.\n"
            "- 'Risks': a table with Risk, Impact and Mitigation, covering only the risks the user gave.\n"
            "- 'Decision Required': the decision asked for, the deadline and the contact person with their details, "
            "if given.\n"
            "- 'Approval': the lines 'Approved by:', 'Signature:' and 'Date:', left empty."
        ),
        required_headings=["Overview", "Problem Statement", "Objectives and Benefits", "Scope", "Timeline", "Budget",
                           "Risks", "Decision Required", "Approval"],
        ready_when="what the project is.",
    ),
    Template(
        id="incident_report",
        name="Incident Report",
        category="General office",
        description="A factual report of a workplace incident, accident, near miss or security breach.",
        instructions=(
            "Write an objective incident report. State facts only, in the past tense, without blame or speculation.\n"
            "- 'Incident Details': a table with Date, Time, Location, Reported By and Type of Incident.\n"
            "- 'Description': what happened, in the order it happened.\n"
            "- 'Persons Involved': names and roles, and any injuries exactly as described. Never invent or assume injuries.\n"
            "- 'Immediate Actions Taken': what was done straight away.\n"
            "- 'Damage and Impact': each item of damage or disruption, with its cost exactly as given (for example "
            "'Ceiling repair: SGD 1,200.00'); never add costs up, even if asked. Write 'None reported' if nothing was given.\n"
            "- 'Root Cause': if the notes say what caused it, or what someone found when they checked (a plumber, "
            "technician or officer), write that here as their finding. Use a placeholder for the root cause "
            "investigation only when the notes give no cause at all.\n"
            "- 'Corrective Actions': a table with Action, Owner and Target Date.\n"
            "- 'Sign-off': the lines 'Reported by:', 'Signature:', 'Date:', 'Reviewed by (Supervisor):', 'Signature:' "
            "and 'Date:', left empty."
        ),
        required_headings=["Incident Details", "Description", "Persons Involved", "Immediate Actions Taken",
                           "Damage and Impact", "Root Cause", "Corrective Actions", "Sign-off"],
        ready_when="what happened.",
    ),
    Template(
        id="sop",
        name="Standard Operating Procedure",
        category="General office",
        description="Step-by-step instructions (SOP) for carrying out a routine task or process.",
        instructions=(
            "Write a clear standard operating procedure.\n"
            "- 'Document Control': a table with SOP Number ([TO BE CONFIRMED] if not given), Version 1.0, Effective Date and Owner.\n"
            "- 'Purpose' and 'Scope': one short paragraph each.\n"
            "- 'Responsibilities': who does what, as a bulleted list.\n"
            "- 'Procedure': numbered steps, each starting with a verb (for example 'Check', 'Record'). One action per step.\n"
            "- 'Records': what must be recorded or filed, and where."
        ),
        required_headings=["Document Control", "Purpose", "Scope", "Responsibilities", "Procedure", "Records"],
        ready_when="the task or process to describe.",
    ),
    # ---------------------------------------------------------------- HR
    Template(
        id="job_offer",
        name="Job Offer Letter",
        category="HR",
        description="A letter offering employment to a candidate, with role, salary and start date.",
        instructions=(
            "Write a formal job offer letter from <<ORGANISATION>> to the candidate.\n"
            "- Start with today's date and the candidate's name and address ([TO BE CONFIRMED] if not given).\n"
            "- Bold subject line: 'Re: Offer of Employment - <position>'.\n"
            "- 'Dear <name>,' then one paragraph offering the position.\n"
            "- A table 'Terms of Employment' with Position, Department, Reporting To, Start Date, Monthly Basic Salary (SGD), "
            "Probation Period, Working Hours and Annual Leave. Use only values the user gave.\n"
            "- A paragraph asking the candidate to sign and return a copy by a given date to accept.\n"
            "- 'Yours sincerely,' then the sender's name and title, then an 'Acceptance' block with the lines 'Signature:' and 'Date:' for the candidate, left empty.\n"
            f"- {NO_GUESSING}"
        ),
        required_patterns=[r"(?m)^\**Dear ", r"Yours sincerely", r"(?i)acceptance"],
        ready_when="the candidate's name and the position.",
    ),
    Template(
        id="reference_letter",
        name="Reference Letter",
        category="HR",
        description="A letter of reference or recommendation for a current or former employee.",
        instructions=(
            "Write a professional reference letter.\n"
            "- Start with today's date and 'To Whom It May Concern' unless a recipient is named.\n"
            "- State the employee's position and period of employment (only as given).\n"
            "- Describe responsibilities and strengths using only what the user said; do not add achievements.\n"
            "- End with a recommendation sentence, the referee's name, title and contact details ([TO BE CONFIRMED] if not given)."
        ),
        required_patterns=[r"(?i)to whom it may concern|dear "],
        ready_when="the employee's name and role.",
    ),
    Template(
        id="resignation_letter",
        name="Resignation Letter",
        category="HR",
        description="An employee's letter resigning from their position.",
        instructions=(
            "Write a polite and positive resignation letter from the employee to their manager.\n"
            "- Start with today's date and the manager's name.\n"
            "- First paragraph: the resignation, position, and last working day (only if given; notice periods must not be calculated).\n"
            "- Second paragraph: brief thanks; no complaints or reasons unless the user asks.\n"
            "- Third paragraph: offer to help with the handover.\n"
            "- 'Yours sincerely,' and the employee's name."
        ),
        required_patterns=[r"(?m)^\**Dear ", r"Yours sincerely"],
        ready_when="the employee's position, or the intent to resign.",
    ),
    # ---------------------------------------------------------------- legal
    Template(
        id="nda",
        name="Non-Disclosure Agreement",
        category="Legal",
        description="A confidentiality agreement (NDA) between the organisation and another party.",
        instructions=(
            "Draft a mutual non-disclosure agreement under the laws of Singapore.\n"
            f"- Directly under the title, add this note in italics: '{LEGAL_DISCLAIMER}'\n"
            "- 'Parties': <<ORGANISATION>> and the other party (name, UEN and address; [TO BE CONFIRMED] if not given).\n"
            "- 'Purpose': why confidential information will be shared.\n"
            "- 'Definition of Confidential Information', 'Obligations', 'Exclusions', 'Term' (only the duration the user gave), "
            "'Return of Information' and 'Governing Law' (Singapore): numbered clauses (1.1, 1.2 ...).\n"
            "- 'Signatures': a table with columns for each party and rows for Name, Title, Signature and Date, left blank."
        ),
        required_headings=["Parties", "Purpose", "Definition of Confidential Information", "Obligations", "Exclusions",
                           "Term", "Return of Information", "Governing Law", "Signatures"],
        required_patterns=[LEGAL_DISCLAIMER_PATTERN],
        ready_when="the other party.",
    ),
    Template(
        id="service_agreement",
        name="Service Agreement",
        category="Legal",
        description="A contract for services provided by or to the organisation (scope, fees, payment terms).",
        instructions=(
            "Draft a service agreement under the laws of Singapore.\n"
            f"- Directly under the title, add this note in italics: '{LEGAL_DISCLAIMER}'\n"
            "- 'Parties': the service provider and the client, with names, UEN and addresses ([TO BE CONFIRMED] if not given).\n"
            "- 'Scope of Services': a numbered list of exactly the services the user described.\n"
            "- 'Fees and Payment': a table of fees in SGD and the payment terms. Use only amounts the user gave and never calculate totals or GST.\n"
            "- 'Term and Termination', 'Confidentiality', 'Liability' and 'Governing Law' (Singapore): numbered clauses.\n"
            "- 'Signatures': a table with columns for each party and rows for Name, Title, Signature and Date, left blank."
        ),
        required_headings=["Parties", "Scope of Services", "Fees and Payment", "Term and Termination",
                           "Confidentiality", "Liability", "Governing Law", "Signatures"],
        required_patterns=[LEGAL_DISCLAIMER_PATTERN],
        ready_when="the parties or the services.",
    ),
    # ---------------------------------------------------------------- clinic (for clinic staff)
    Template(
        id="medical_certificate",
        name="Medical Certificate",
        category="Clinic",
        description="A medical certificate prepared by clinic staff for a doctor to check and sign.",
        instructions=(
            "Prepare a medical certificate on behalf of <<CLINIC>> for the doctor to check and sign. "
            "You are helping clinic staff with the paperwork; you are not making any medical judgement.\n"
            "- 'Patient Details': a table with Name, NRIC/FIN (masked, for example S****567D) and Date of Consultation.\n"
            "- 'Certification': 'This is to certify that the above-named patient is unfit for duty from <start> to <end> "
            "(<n> day(s)) inclusive.' Use only dates and days the staff gave; never calculate the number of days.\n"
            "- Do not include a diagnosis unless the staff typed one, and never invent symptoms, treatment or advice.\n"
            "- 'Doctor': the lines 'Doctor:', 'MCR No.:', 'Signature:' and 'Clinic Stamp:', left empty."
        ),
        required_headings=["Patient Details", "Certification", "Doctor"],
        ready_when="the patient's name and the unfit-for-duty dates. A diagnosis is NOT needed and must not be asked for.",
    ),
    Template(
        id="general",
        name="General Document",
        category="General",
        description="Any other office document that does not match a specific template.",
        instructions="Choose a sensible professional structure for this kind of document, with clear section headings.",
    ),
]

TEMPLATES_BY_ID: dict[str, Template] = {t.id: t for t in TEMPLATES}


def get_template(template_id: str) -> Template:
    """Return the template with this id, or the general template if the id is unknown."""
    return TEMPLATES_BY_ID.get(template_id, TEMPLATES_BY_ID["general"])


def with_names(text: str, organisation: str, clinic: str) -> str:
    """Fill the organisation and clinic names into a template's instructions."""
    return text.replace(ORG_MARKER, organisation).replace(CLINIC_MARKER, clinic)


# Usual titles of each document type in Chinese and Malay. Small models otherwise pick near-misses
# (in testing: 离职申请, "resignation application", for a leave request; 过境假, "transit leave").
LOCAL_NAMES: dict[str, dict[str, str]] = {
    "leave_request": {"Chinese (Simplified)": "请假申请", "Bahasa Melayu": "Permohonan Cuti"},
    "formal_letter": {"Chinese (Simplified)": "正式信函", "Bahasa Melayu": "Surat Rasmi"},
    "meeting_minutes": {"Chinese (Simplified)": "会议记录", "Bahasa Melayu": "Minit Mesyuarat"},
    "memo": {"Chinese (Simplified)": "内部备忘录", "Bahasa Melayu": "Memo Dalaman"},
    "business_report": {"Chinese (Simplified)": "业务报告", "Bahasa Melayu": "Laporan Perniagaan"},
    "project_proposal": {"Chinese (Simplified)": "项目建议书", "Bahasa Melayu": "Kertas Cadangan Projek"},
    "incident_report": {"Chinese (Simplified)": "事故报告", "Bahasa Melayu": "Laporan Insiden"},
    "sop": {"Chinese (Simplified)": "标准作业程序", "Bahasa Melayu": "Prosedur Operasi Standard"},
    "job_offer": {"Chinese (Simplified)": "录用通知书", "Bahasa Melayu": "Surat Tawaran Kerja"},
    "reference_letter": {"Chinese (Simplified)": "推荐信", "Bahasa Melayu": "Surat Rujukan"},
    "resignation_letter": {"Chinese (Simplified)": "辞职信", "Bahasa Melayu": "Surat Peletakan Jawatan"},
    "nda": {"Chinese (Simplified)": "保密协议", "Bahasa Melayu": "Perjanjian Kerahsiaan"},
    "service_agreement": {"Chinese (Simplified)": "服务协议", "Bahasa Melayu": "Perjanjian Perkhidmatan"},
    "medical_certificate": {"Chinese (Simplified)": "病假证明", "Bahasa Melayu": "Sijil Cuti Sakit"},
}
