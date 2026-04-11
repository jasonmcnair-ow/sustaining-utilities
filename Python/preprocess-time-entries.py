from cmath import log
from fileinput import filename
import csv
import time
import pandas as pd
import yaml
import warnings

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
    return [ticket_name for ticket_name, _ in get_rcga_ticket_items(ticket_refs) if ticket_name.startswith('LT')]


def get_rcga_ticket_items(ticket_refs):
    # Required format:
    # rcga_tickets:
    #   'AHQ:PP': 0.50
    #   'AHQ:AOv3': 0.30
    if isinstance(ticket_refs, dict):
        return [(name, float(percent)) for name, percent in ticket_refs.items()]

    raise ValueError('rcga_tickets must be a mapping of ticket name to percent in time-entries-config.yaml')


def resolve_ticket_reference(ticket_ref):
    return TICKET_LOOKUP.get(ticket_ref, ticket_ref)


def allocate_hours_by_percent(remaining_hours, percentages):
    """
    Allocate remaining_hours among entries using .25 increments, staying as close to percentages as possible.
    
    remaining_hours: float, hours to allocate
    percentages: list of floats summing to 1.0
    
    Returns: list of floats in .25 increments summing to remaining_hours.
    """
    if not percentages:
        return []

    if any(pct < 0 for pct in percentages):
        raise ValueError('rcga_tickets percent values must be non-negative')

    total_percent = sum(percentages)
    if total_percent <= 0:
        raise ValueError('rcga_tickets percent values must sum to a value greater than zero')

    normalized = [pct / total_percent for pct in percentages]

    # Each ticket cannot exceed its configured percentage of the 40-hour week.
    max_per_ticket = [int((40 * pct) * 4) / 4 for pct in percentages]

    # Calculate ideal allocations
    ideals = [remaining_hours * pct for pct in normalized]
    
    # Round down to nearest .25
    allocations = [min(int(ideal * 4) / 4, max_per_ticket[i]) for i, ideal in enumerate(ideals)]
    
    # Calculate deficit
    total_allocated = sum(allocations)
    deficit = remaining_hours - total_allocated
    
    # Distribute deficit in .25 increments by rounding up entries closest to their next .25
    while deficit > 0.001:  # account for floating point errors
        # Find candidates that can be rounded up
        candidates = []
        for i, alloc in enumerate(allocations):
            next_quarter = int(alloc * 4 + 1) / 4
            if next_quarter - alloc <= deficit + 0.001 and next_quarter <= max_per_ticket[i] + 1e-9:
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


def get_most_recent_workweek_dates():
    today = pd.Timestamp.today().normalize()
    monday = today - pd.Timedelta(days=today.weekday())
    return [monday + pd.Timedelta(days=i) for i in range(5)]


def format_date(date_value):
    return f"{date_value.month}/{date_value.day}/{date_value.year}"


def place_explicit_entries(explicit_entries, day_remaining):
    scheduled = []

    for entry in explicit_entries:
        hours = float(entry['Hours Worked'])
        placed = False

        for day in day_remaining:
            if day_remaining[day] + 1e-9 >= hours:
                output_entry = dict(entry)
                output_entry['date'] = format_date(day)
                scheduled.append(output_entry)
                day_remaining[day] -= hours
                placed = True
                break

        if not placed:
            raise ValueError('Explicit entries exceed 40 hours or cannot fit into 8-hour workdays')

    return scheduled


def place_rcga_entries(rcga_allocations, day_remaining):
    scheduled = []

    for ticket_name, ticket_id, hours in rcga_allocations:
        remaining_for_ticket = float(hours)
        while remaining_for_ticket > 1e-9:
            next_day = None
            for day in day_remaining:
                if day_remaining[day] > 1e-9:
                    next_day = day
                    break

            if next_day is None:
                raise ValueError('Unable to place RCGA entries into 8-hour workdays')

            chunk = min(remaining_for_ticket, day_remaining[next_day])
            chunk = round(chunk * 4) / 4

            if chunk <= 0:
                raise ValueError('Unable to place RCGA entries with .25-hour increments')

            scheduled.append({
                'date': format_date(next_day),
                'effortType': 'Admin',
                'Subject': f'RCGA allocation - {ticket_name}',
                'Hours Worked': chunk,
                'Description': f'RCGA:RCGA:::RCGA allocation - {ticket_name}',
                'ticket': ticket_id
            })

            day_remaining[next_day] -= chunk
            remaining_for_ticket -= chunk

    return scheduled


def print_friendly_table(df):
    if df.empty:
        print('(no rows)')
        return

    display_df = df.fillna('').astype(str)
    headers = list(display_df.columns)

    widths = []
    for column in headers:
        max_value_len = display_df[column].map(len).max()
        widths.append(max(len(column), max_value_len))

    divider = '+' + '+'.join('-' * (w + 2) for w in widths) + '+'
    header_row = '| ' + ' | '.join(headers[i].ljust(widths[i]) for i in range(len(headers))) + ' |'

    print(divider)
    print(header_row)
    print(divider)

    for _, row in display_df.iterrows():
        row_text = '| ' + ' | '.join(row[headers[i]].ljust(widths[i]) for i in range(len(headers))) + ' |'
        print(row_text)

    print(divider)


def preprocess_data():
    df = pd.read_csv('time-entries.csv')
    
    # Collect all LT ticket numbers to resolve: from data, config RCGA references, and TICKET_LOOKUP values
    ticket_numbers = list(filter(lambda sp: sp is not None and sp.startswith('LT'), map(get_ticket_number_from_subproject, df.subproject.unique().tolist())))
    ticket_numbers.extend(get_config_ticket_numbers(RCGA_TICKETS))
    ticket_numbers.extend([v for v in TICKET_LOOKUP.values() if isinstance(v, str) and v.startswith('LT')])
    ticket_numbers = list(dict.fromkeys(ticket_numbers))

    ticket_ids = ticket_lookup(ticket_numbers)
    
    # Update TICKET_LOOKUP to resolve LT references to case IDs
    for key, value in TICKET_LOOKUP.items():
        if isinstance(value, str) and value.startswith('LT') and value in ticket_ids:
            TICKET_LOOKUP[key] = ticket_ids[value]
    TICKET_LOOKUP.update(ticket_ids)

    # Filter out RCGA input entries; RCGA is generated from remainder allocation.
    df_work = df[df['project'] != 'RCGA'].copy()

    # Build output rows from source entries while keeping original output columns.
    df_work['ticket'] = df_work.apply(get_ticket_for_row, axis=1)
    df_work['Subject'] = df_work['subject']
    df_work['Hours Worked'] = df_work['time']
    df_work['Description'] = df_work['project'] + ':' + df_work['subproject'] + ':::' + df_work['subject']
    explicit_entries = df_work[['effortType', 'Subject', 'Hours Worked', 'Description', 'ticket']].to_dict('records')

    explicit_hours = float(df_work['time'].sum())
    if explicit_hours > 40 + 1e-9:
        raise ValueError('Explicit non-RCGA entries exceed 40 hours and cannot be scheduled into one workweek')

    remaining_hours = round(40 - explicit_hours, 2)

    workdays = get_most_recent_workweek_dates()
    day_remaining = {day: 8.0 for day in workdays}

    scheduled_explicit = place_explicit_entries(explicit_entries, day_remaining)

    rcga_rows = []
    if remaining_hours > 1e-9:
        rcga_ticket_items = get_rcga_ticket_items(RCGA_TICKETS)
        percentages = [percent for _, percent in rcga_ticket_items]
        allocations = allocate_hours_by_percent(remaining_hours, percentages)
        rcga_allocations = []
        for (ticket_name, _), hours in zip(rcga_ticket_items, allocations):
            if hours > 1e-9:
                ticket_id = resolve_ticket_reference(ticket_name)
                rcga_allocations.append((ticket_name, ticket_id, hours))

        rcga_rows = place_rcga_entries(rcga_allocations, day_remaining)

    output_df = pd.DataFrame(scheduled_explicit + rcga_rows, columns=['date', 'effortType', 'Subject', 'Hours Worked', 'Description', 'ticket'])

    total_output_hours = float(output_df['Hours Worked'].sum())
    if abs(total_output_hours - 40.0) > 1e-9:
        warnings.warn(
            f'Output hours total {total_output_hours} does not equal 40.0. '
            'This can occur when RCGA percentage caps prevent allocating the full remainder.',
            RuntimeWarning,
        )
        raise ValueError(f'Output total must be exactly 40.0 hours; got {total_output_hours}')

    print_friendly_table(output_df)
    output_df.to_csv('time-entries-preprocess-output.csv', index=False)


def execute():
    print("Preprocessing...")
    preprocess_data()
    print("Complete!!")


execute()
