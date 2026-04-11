import csv

from salesforce_service import create_time_entries

records = []

with open('time-entries-preprocess-output.csv', encoding='utf-8-sig') as csvfile:
    reader = csv.DictReader(csvfile)
    for row in reader:
        records.append(row)

# Need check here for >40 and <50 hours per week
create_time_entries(records)