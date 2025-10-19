import os
import sys
import json
import subprocess
from pathlib import Path

def run_test(command, input_path):
    with open(input_path, 'r') as f_in:
        input_data = f_in.read()
    
    try:
        result = subprocess.run(
            command,
            input=input_data,
            capture_output=True,
            text=True,
            shell=True,
            timeout=10
        )
        if result.returncode != 0:
            print(f"Error running command. Stderr:\n{result.stderr}")
            return None
        return json.loads(result.stdout)
    except subprocess.TimeoutExpired:
        print("Command timed out after 10 seconds.")
        return None
    except json.JSONDecodeError:
        print(f"Failed to decode JSON from stdout:\n{result.stdout}")
        return None
    except Exception as e:
        print(f"An unexpected error occurred: {e}")
        return None

def main(factory_cmd, belts_cmd):
    samples_dir = Path("tests") / "samples"
    if not samples_dir.is_dir():
        print(f"Error: Sample directory not found at '{samples_dir}'")
        sys.exit(1)

    print("--- Running Factory Samples ---")
    factory_files = sorted(list(samples_dir.glob("factory_*.in.json")))
    for in_file in factory_files:
        print(f"Testing {in_file.name}...")
        out_file = in_file.with_suffix('').with_suffix('.out.json')
        if not out_file.exists():
            print(f"Warning: Corresponding output file {out_file.name} not found. Skipping verification.")
            continue
        
        with open(out_file, 'r') as f:
            expected_output = json.load(f)
        
        actual_output = run_test(factory_cmd, in_file)
        
        if actual_output:
            if actual_output.get("status") == expected_output.get("status"):
                print("Status OK")
            else:
                print(f"Status Mismatch: Expected '{expected_output.get('status')}', Got '{actual_output.get('status')}'")


    print("\n--- Running Belts Samples ---")
    belts_files = sorted(list(samples_dir.glob("belts_*.in.json")))
    for in_file in belts_files:
        print(f"Testing {in_file.name}...")
        out_file = in_file.with_suffix('').with_suffix('.out.json')
        if not out_file.exists():
            print(f" Warning: Corresponding output file {out_file.name} not found. Skipping verification.")
            continue

        with open(out_file, 'r') as f:
            expected_output = json.load(f)

        actual_output = run_test(belts_cmd, in_file)
        
        if actual_output:
            if actual_output.get("status") == expected_output.get("status"):
                print(" Status OK")
            else:
                print(f"Status Mismatch: Expected '{expected_output.get('status')}', Got '{actual_output.get('status')}'")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python run_samples.py \"<factory_command>\" \"<belts_command>\"")
        print("Example: python run_samples.py \"python factory/main.py\" \"python belts/main.py\"")
        sys.exit(1)
    
    main(sys.argv[1], sys.argv[2])