"""Synthetic notices with direct questions, paraphrases and hard negatives."""

from typing import NamedTuple


class Fact(NamedTuple):
    text: str
    direct: str
    paraphrase: str
    missing: str


TUNE = [
    Fact(
        "The shuttle leaves from gate seven.",
        "Where does the shuttle leave from?",
        "Where can I catch the bus?",
        "When does the shuttle leave?",
    ),
    Fact(
        "The information desk opens at 8 AM.",
        "When does the information desk open?",
        "When can I first visit the help counter?",
        "When does the information desk close?",
    ),
    Fact(
        "The print office is in building Cedar.",
        "Where is the print office?",
        "Where can staff get papers printed?",
        "What is the print office phone number?",
    ),
    Fact(
        "The staff gym closes at 9 PM.",
        "When does the staff gym close?",
        "When does the employee fitness center shut?",
        "How much is staff gym membership?",
    ),
    Fact(
        "The volunteer coordinator is Alex Green.",
        "Who is the volunteer coordinator?",
        "Who organizes volunteers?",
        "Where is the volunteer coordinator based?",
    ),
    Fact(
        "Bicycle racks are beside the west entrance.",
        "Where are bicycle racks?",
        "Where can I park a bike?",
        "How many bicycle racks are available?",
    ),
    Fact(
        "The training room has thirty chairs.",
        "How many chairs are in the training room?",
        "How many seats does the classroom have?",
        "Where is the training room?",
    ),
    Fact(
        "The library is on level four.",
        "Where is the library?",
        "Where can I borrow books?",
        "When is the library open?",
    ),
    Fact(
        "The payroll team meets on Fridays.",
        "When does the payroll team meet?",
        "When is the pay department meeting?",
        "Where does the payroll team meet?",
    ),
    Fact(
        "The lost property office is near reception.",
        "Where is the lost property office?",
        "Where is lost and found?",
        "When is the lost property office open?",
    ),
    Fact(
        "The garden gate opens at sunrise.",
        "When does the garden gate open?",
        "When can people enter the garden?",
        "Where is the garden gate?",
    ),
    Fact(
        "The conference hall seats eighty people.",
        "How many people does the conference hall seat?",
        "How many attendees fit in the meeting hall?",
        "How much does the conference hall cost?",
    ),
]

HOLDOUT = [
    Fact(
        "The gift shop opens at 10 AM.",
        "When does the gift shop open?",
        "When can I start shopping for gifts?",
        "Where is the gift shop?",
    ),
    Fact(
        "The mail room is in the basement.",
        "Where is the mail room?",
        "Where are letters sorted?",
        "When does the mail room close?",
    ),
    Fact(
        "The night supervisor is Casey Hall.",
        "Who is the night supervisor?",
        "Who manages the overnight shift?",
        "When does the night supervisor start?",
    ),
    Fact(
        "The auditorium has six exits.",
        "How many exits does the auditorium have?",
        "How many ways out of the auditorium are there?",
        "Where is the auditorium?",
    ),
    Fact(
        "The records counter is beside the south lobby.",
        "Where is the records counter?",
        "Where can I find the archives desk?",
        "When does the records counter open?",
    ),
    Fact(
        "The cleaning team arrives at noon.",
        "When does the cleaning team arrive?",
        "When do the cleaners get here?",
        "Who manages the cleaning team?",
    ),
    Fact(
        "The quiet room is on the fifth floor.",
        "Where is the quiet room?",
        "Where can I find a peaceful space?",
        "How many seats are in the quiet room?",
    ),
    Fact(
        "The transport desk closes at midnight.",
        "When does the transport desk close?",
        "When does the travel counter shut?",
        "Who runs the transport desk?",
    ),
    Fact(
        "The parking garage has three levels.",
        "How many levels does the parking garage have?",
        "How many floors are in the car park?",
        "How much does the parking garage cost?",
    ),
    Fact(
        "The staff entrance is on Maple Street.",
        "Where is the staff entrance?",
        "Where do employees enter?",
        "When is the staff entrance locked?",
    ),
    Fact(
        "The annual workshop takes place in March.",
        "When is the annual workshop?",
        "When is the yearly training event?",
        "Where is the annual workshop?",
    ),
    Fact(
        "The uniform store is next to the elevators.",
        "Where is the uniform store?",
        "Where can I collect work clothes?",
        "When does the uniform store close?",
    ),
]
