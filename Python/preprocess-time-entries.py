from cmath import log
from fileinput import filename
import csv
import time
import pandas as pd
import yaml

from salesforce_service import ticket_lookup

with open('time-entries-config.yaml', 'r') as _f:
    _config = yaml.safe_load(_f)

RCGA_TICKETS = _config['rcga_tickets']
TICKET_LOOKUP = _config['ticket_lookup']

def get_ticket_number_from_subproject(subproject):
    subproject_split = subproject.split(':')
    if len(subproject_split) > 1 and subproject_split[1].startswith('LT'):
        return subproject_split[1]


def get_ticket_for_row(row):
    sf_ticket = get_ticket_number_from_subproject(row['subproject'])
    combined = row['project'] + ':' + row['subproject']


    return TICKET_LOOKUP[sf_ticket] if sf_ticket else TICKET_LOOKUP[combined]


def get_config_ticket_numbers(ticket_refs):
    return [ticket_ref for ticket_ref in ticket_refs if isinstance(ticket_ref, str) and ticket_ref.startswith('LT')]


def resolve_ticket_reference(ticket_ref):
    return TICKET_LOOKUP.get(ticket_ref, ticket_ref)


def preprocess_data():
    df = pd.read_csv('time-entries.csv')


    ticket_numbers = list(filter(lambda sp: sp is not None and sp.startswith('LT'), map(get_ticket_number_from_subproject, df.subproject.unique().tolist())))
    ticket_numbers.extend(get_config_ticket_numbers(RCGA_TICKETS))
    ticket_numbers = list(dict.fromkeys(ticket_numbers))

    ticket_ids = ticket_lookup(ticket_numbers)

    TICKET_LOOKUP.update(ticket_ids)


    aggregation = pd.concat([df.groupby(['date', 'project', 'subproject', 'effortType'])['subject'].apply(';'.join), df.groupby(['date', 'project', 'subproject', 'effortType']).sum(numeric_only=True)], axis=1).reset_index()

    aggregation['comb-project-subproject'] = aggregation['project'] + ':' + aggregation['subproject'] + ':::' + aggregation['subject']

    
    rcga_aggregation = aggregation.loc[aggregation['project'] == 'RCGA'].copy()
    other_aggregation = aggregation.loc[aggregation['project'] != 'RCGA'].copy()


    rcga_df = pd.DataFrame([resolve_ticket_reference(ticket_ref) for ticket_ref in RCGA_TICKETS])

    rcga_aggregation['key'] = 0
    rcga_df['key'] = 0

    rcga_join = rcga_aggregation.merge(rcga_df, on='key', how='outer')

    rcga_join = rcga_join.rename(columns={0: 'ticket'})

    other_aggregation['ticket'] = other_aggregation.apply(
        get_ticket_for_row, axis=1)


    both = pd.concat([rcga_join, other_aggregation])

    both = both.rename(
        columns={'subject': 'Subject', 'comb-project-subproject': 'Description', 'time': 'Hours Worked'})

    both = both.drop(columns=['project', 'subproject', 'key'])

    print(both)

    both.to_csv('time-entries-preprocess-output.csv', index=False)


def execute():
    print("Preprocessing...")
    preprocess_data()
    print("Complete!!")


execute()
