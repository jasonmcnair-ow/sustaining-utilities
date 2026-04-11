from cmath import log
from fileinput import filename
import csv
import time
import pandas as pd
import yaml
from datetime import datetime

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
    return [ticket_ref['name'] for ticket_ref in ticket_refs if isinstance(ticket_ref, dict) and 'name' in ticket_ref and ticket_ref['name'].startswith('LT')]


def resolve_ticket_reference(ticket_ref):
    return TICKET_LOOKUP.get(ticket_ref, ticket_ref)


def allocate_hours_by_percent(remaining_hours, percentages):
    """
    Allocate remaining_hours among entries using .25 increments, staying as close to percentages as possible.
    
    remaining_hours: float, hours to allocate
    percentages: list of floats summing to 1.0
    
    Returns: list of floats in .25 increments summing to remaining_hours.
    """
    num_entries = len(percentages)
    
    # Calculate ideal allocations
    ideals = [remaining_hours * pct for pct in percentages]
    
    # Round down to nearest .25
    allocations = [int(ideal * 4) / 4 for ideal in ideals]
    
    # Calculate deficit
    total_allocated = sum(allocations)
    deficit = remaining_hours - total_allocated
    
    # Distribute deficit in .25 increments by rounding up entries closest to their next .25
    while deficit > 0.001:  # account for floating point errors
        # Find candidates that can be rounded up
        candidates = []
        for i, alloc in enumerate(allocations):
            next_quarter = int(alloc * 4 + 1) / 4
            if next_quarter - alloc <= deficit + 0.001:  # can fit this increase
                overshoot = next_quarter - ideals[i]  # how much we overshoot ideal
                candidates.append((overshoot, i))
        
        if not candidates:
            break
        
        # Pick the one with smallest overshoot (closest to ideal when rounded up)
        candidates.sort()
        _, idx = candidates[0]
        allocations[idx] = int(allocations[idx] * 4 + 1) / 4
        deficit = remaining_hours - sum(allocations)
    
    return allocations


def preprocess_data():
    df = pd.read_csv('time-entries.csv')
    
    # Resolve ticket lookup for LT tickets in config
    ticket_numbers = list(filter(lambda sp: sp is not None and sp.startswith('LT'), map(get_ticket_number_from_subproject, df.subproject.unique().tolist())))
    ticket_numbers.extend(get_config_ticket_numbers(RCGA_TICKETS))
    ticket_numbers = list(dict.fromkeys(ticket_numbers))

    ticket_ids = ticket_lookup(ticket_numbers)
    TICKET_LOOKUP.update(ticket_ids)

    # Parse dates and add ISO week column
    df['date'] = pd.to_datetime(df['date'])
    df['iso_week'] = df['date'].apply(lambda x: x.isocalendar()[1])
    df['iso_year'] = df['date'].apply(lambda x: x.isocalendar()[0])
    df['year_week'] = df['iso_year'].astype(str) + '-W' + df['iso_week'].astype(str).str.zfill(2)
    
    # Filter out RCGA entries as they will be generated from allocation logic
    df_work = df[df['project'] != 'RCGA'].copy()

    # Build output rows directly from source entries while keeping original output columns.
    df_work['ticket'] = df_work.apply(get_ticket_for_row, axis=1)
    df_work['date'] = df_work['date'].apply(lambda d: f"{d.month}/{d.day}/{d.year}")
    df_work['Subject'] = df_work['subject']
    df_work['Hours Worked'] = df_work['time']
    df_work['Description'] = df_work['project'] + ':' + df_work['subproject'] + ':::' + df_work['subject']
    output_df = df_work[['date', 'effortType', 'Subject', 'Hours Worked', 'Description', 'ticket']].copy()
    
    # Calculate hours by week from non-RCGA entries only
    weekly_hours = df_work.groupby('year_week')['time'].sum()
    
    # Generate RCGA fill entries for each week with hours remaining
    rcga_rows = []
    for week, total_hours in weekly_hours.items():
        remaining = 40 - total_hours
        if remaining > 0.001:  # only allocate if there's meaningful remainder
            # Get percentages for RCGA tickets
            percentages = [ticket['percent'] for ticket in RCGA_TICKETS]
            allocations = allocate_hours_by_percent(remaining, percentages)
            
            # Get a sample date from this week for the RCGA entries
            week_dates = df[df['year_week'] == week]['date'].unique()
            sample_date_dt = pd.to_datetime(week_dates[0])
            sample_date = f"{sample_date_dt.month}/{sample_date_dt.day}/{sample_date_dt.year}"
            
            for ticket_config, hours in zip(RCGA_TICKETS, allocations):
                ticket_name = ticket_config['name']
                ticket_id = resolve_ticket_reference(ticket_name)
                if hours > 0.001:
                    rcga_rows.append({
                        'date': sample_date,
                        'effortType': 'Admin',
                        'Subject': f'RCGA allocation - {ticket_name}',
                        'Hours Worked': hours,
                        'Description': f'RCGA:RCGA:::RCGA allocation - {ticket_name}',
                        'ticket': ticket_id
                    })
    
    if rcga_rows:
        rcga_df = pd.DataFrame(rcga_rows)
        output_df = pd.concat([output_df, rcga_df], ignore_index=True)
    
    print(output_df)
    output_df.to_csv('time-entries-preprocess-output.csv', index=False)


def execute():
    print("Preprocessing...")
    preprocess_data()
    print("Complete!!")


execute()
