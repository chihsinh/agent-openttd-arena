#!/usr/bin/env python3
"""Poll company financial data and model costs every month, save to CSV/JSON."""

import sys
import time
import csv
import json
from pathlib import Path
from datetime import datetime
from calendar import monthrange

sys.path.insert(0, str(Path(__file__).parent))
from admin_client import OpenTTDAdminClient as C

def ottd_date_to_year_month(date_raw):
    """Convert OpenTTD's raw date (days) to year and month."""
    year = 0
    days_remaining = date_raw
    
    while True:
        is_leap = (year % 4 == 0 and year % 100 != 0) or (year % 400 == 0)
        days_this_year = 366 if is_leap else 365
        
        if days_remaining < days_this_year:
            break
        
        days_remaining -= days_this_year
        year += 1
    
    for month in range(1, 13):
        days_in_month = monthrange(year, month)[1]
        if days_remaining < days_in_month:
            return year, month
        days_remaining -= days_in_month

    raise ValueError(f"Invalid day within year: {days_remaining}")

def read_model_costs(cost_file):
    """Read cumulative model costs from shared state file."""
    if not Path(cost_file).exists():
        return {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "usd": 0.0}
    
    try:
        with open(cost_file) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "usd": 0.0}

def poll_finances_and_costs(
    output_file="finances.csv",
    interval_months=1,
    admin_port=3977,
    admin_pw="nutzarena",
    model_cost_file=None,
    end_condition_callback=None
):
    """
    Poll financial data and model costs every interval_months.
    
    Args:
        output_file: CSV output path
        interval_months: Polling interval in months
        admin_port: OpenTTD admin port
        admin_pw: Admin password
        model_cost_file: Path to benchmark's model cost state file (read-only)
        end_condition_callback: Function called each poll, return True to stop
    """
    
    c = C(password=admin_pw, port=admin_port)
    c.connect()
    
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    json_path = output_path.with_suffix('.json')
    
    # CSV header includes model cost columns
    csv_header = [
        "timestamp", "in_game_date", "year", "month",
        "company_id", "name", "manager",
        "money", "loan", "income", "vehicles", "stations", "value",
        "model_prompt_tokens", "model_completion_tokens", "model_cached_tokens", "model_cost_usd"
    ]
    
    last_month = None
    all_data = []
    
    print(f"Connected. Polling financial data every {interval_months} month(s)...")
    print(f"Saving to: {output_path}")
    
    csv_file = output_path.open("w", newline="")
    csv_writer = csv.DictWriter(csv_file, fieldnames=csv_header)
    csv_writer.writeheader()
    
    try:
        while True:
            c._poll(1)
            
            if c.date and "raw" in c.date:
                year, month = ottd_date_to_year_month(c.date["raw"])
                
                # Check if we've reached the next polling interval
                if last_month is None or (year * 12 + month) >= (last_month[0] * 12 + last_month[1]) + interval_months:
                    last_month = (year, month)
                    
                    # Read current model costs from benchmark's state file
                    model_costs = {}
                    if model_cost_file:
                        model_costs = read_model_costs(model_cost_file)
                    else:
                        model_costs = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "usd": 0.0}
                    
                    # Poll company data
                    companies = getattr(c, "companies", {})
                    
                    for company_id, company_info in companies.items():
                        row = {
                            "timestamp": datetime.now().isoformat(),
                            "in_game_date": f"{year}-{month:02d}",
                            "year": year,
                            "month": month,
                            "company_id": company_id,
                            "name": company_info.get("name", "Unknown"),
                            "manager": company_info.get("manager", "Unknown"),
                            "money": company_info.get("money", 0),
                            "loan": company_info.get("loan", 0),
                            "income": company_info.get("income", 0),
                            "vehicles": company_info.get("vehicles", 0),
                            "stations": company_info.get("stations", 0),
                            "value": int(company_info.get("money", 0)) - int(company_info.get("loan", 0)),
                            "model_prompt_tokens": model_costs.get("prompt_tokens", 0),
                            "model_completion_tokens": model_costs.get("completion_tokens", 0),
                            "model_cached_tokens": model_costs.get("cached_tokens", 0),
                            "model_cost_usd": model_costs.get("usd", 0.0),
                        }
                        
                        csv_writer.writerow(row)
                        all_data.append(row)
                        
                        print(f"{year}-{month:02d} | {company_info.get('name', 'Unknown'):30s} | "
                              f"Money: ${company_info.get('money', 0):>12,} | "
                              f"Vehicles: {company_info.get('vehicles', 0):>3d} | "
                              f"Model cost: ${model_costs.get('usd', 0.0):>8.4f}")
                    
                    csv_file.flush()
                    
                    # Check end condition
                    if end_condition_callback and end_condition_callback(year, month):
                        print(f"End condition reached at {year}-{month:02d}")
                        break
            
            time.sleep(1)
    
    except KeyboardInterrupt:
        print("\nStopped by user.")
    finally:
        csv_file.close()
        c.close()
        
        # Save JSON file
        with json_path.open("w") as f:
            json.dump(all_data, f, indent=2, default=str)
        
        print(f"\nData saved to {output_path} and {json_path}")

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Poll OpenTTD company financial data and model costs")
    parser.add_argument("--output", "-o", default="finances.csv", help="Output CSV file")
    parser.add_argument("--interval", "-i", type=int, default=1, help="Polling interval in months (default: 1)")
    parser.add_argument("--admin-port", type=int, default=3977, help="Admin port (default: 3977)")
    parser.add_argument("--admin-pw", default="nutzarena", help="Admin password")
    parser.add_argument("--model-cost-file", help="Path to benchmark's model cost state file (read-only)")
    
    args = parser.parse_args()
    
    poll_finances_and_costs(
        output_file=args.output,
        interval_months=args.interval,
        admin_port=args.admin_port,
        admin_pw=args.admin_pw,
        model_cost_file=args.model_cost_file
    )