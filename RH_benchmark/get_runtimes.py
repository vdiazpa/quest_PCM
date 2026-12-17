#get_runtimes.py 

# This script will copy the experiment manifest from quest_PCM/RH_benchmark/ and add the runtimes of the experiments that have been run. 
# The manifest with the runtimes will be saved inthe same directory as the original manifest with the name "manifest_with_runtimes.csv".

import pandas as pd
import os
import json

MANIFEST = pd.read_csv("quest_PCM/RH_benchmark/experiment_manifest.csv")
MANIFEST["runtime"] = 0.0
MANIFEST["OFV"] = 0.0
i=0

for index, row in MANIFEST.iterrows():
    i+=1
    exp_name = row["run_id"]
    solve_method = row["solve_method"]

    #Check if the experiment has been run and the runtime.txt file exists
    if os.path.exists(f"quest_PCM/RH_benchmark/runs/{exp_name}"):

        #if exists, remaining horizon is writing the results.json file in a subdirectory called remaining_horizon/, otherwise it is in the main directory. Need to fix this. 
        if row["rh_window_mode"] == "remaining_horizon":
            res_json_path = f"quest_PCM/RH_benchmark/runs/{exp_name}/remaining_horizon/results.json"
        else: 
            res_json_path = f"quest_PCM/RH_benchmark/runs/{exp_name}/results.json"

        if os.path.exists(res_json_path):
            with open(res_json_path) as f:
                
                json_res = json.load(f)
                results  = json_res["results"]
                ofv      = results["OFV"]

                non_gurobi_time = results.get("non_gurobi_time")
                if non_gurobi_time is not None:
                    totaltime = round(float(non_gurobi_time) + float(results["gurobi_solve_time"] or 0.0), 2)
                elif solve_method == "RH":
                    totaltime = round(results["t_dispatch_build"] + results["gurobi_solve_time"] + results["build_time"], 2)
                else:
                    totaltime = round(results["gurobi_solve_time"] + results["build_time"], 2)

                #sanity check
                if i == 1:
                    print("\nReading results.json file for the first experiment: ", exp_name)
                    print(json_res, "\n")
                    print("Total time is: ", totaltime)

                MANIFEST.loc[index, "runtime"] = totaltime
                MANIFEST.loc[index, "OFV"] = round(ofv, 2)

MANIFEST.to_csv("quest_PCM/RH_benchmark/manifest_with_runtimes.csv", index=False)