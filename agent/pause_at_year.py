#!/usr/bin/env python3
"""Pause the game at a specific in-game year and month."""

import sys
import time
sys.path.insert(0, "/Users/chihsinh/Projects/agent-openttd-arena/agent")

from admin_client import OpenTTDAdminClient as C

def ottd_date_to_year_month(date_raw):
    """Convert OpenTTD's raw date (days) to year and month.
    OpenTTD stores dates as days. We need to account for leap years.
    """
    # Calculate leap years from year 0 to find the correct date
    year = 0
    days_remaining = date_raw
    
    while True:
        # Check if current year is a leap year
        is_leap = (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)
        days_this_year = 366 if is_leap else 365
        
        if days_remaining < days_this_year:
            break
        
        days_remaining -= days_this_year
        year += 1
    
    # Now days_remaining is the day within the year (0-based)
    day_in_year = days_remaining
    
    # Calculate month from day_in_year
    # Approximate: 30.42 days per month
    month = int(day_in_year * 12 / days_this_year) + 2
    
    return year, month

def pause_at_year_month(target_year, target_month=1, admin_port=3977, admin_pw="nutzarena"):
    """Connect to OpenTTD and pause when reaching target_year/target_month."""
    c = C(password=admin_pw, port=admin_port)
    c.connect()
    
    print(f"Connected. Waiting for {target_year}-{target_month:02d}...")
    
    while True:
        c._poll(1)  # Poll game state every second
        
        if c.date and "raw" in c.date:
            year, month = ottd_date_to_year_month(c.date["raw"])
            print(f"Current date: {year}-{month:02d}", end='\r')
            
            # Check if we've reached the target month/year
            if year > target_year or (year == target_year and month >= target_month):
                print(f"\nReached {target_year}-{target_month:02d}! Pausing...")
                c.rcon('pause')
                break
        
        time.sleep(1)
    
    c.close()
    print("Done!")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 pause_at_year.py <year> [month]")
        print("Examples:")
        print("  python3 pause_at_year.py 1960          # Pause at year 1960, month 1")
        print("  python3 pause_at_year.py 1960 6        # Pause at year 1960, month 6")
        sys.exit(1)
    
    target_year = int(sys.argv[1])
    target_month = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    
    if not (1 <= target_month <= 12):
        print("Error: month must be between 1 and 12")
        sys.exit(1)
    
    pause_at_year_month(target_year, target_month)