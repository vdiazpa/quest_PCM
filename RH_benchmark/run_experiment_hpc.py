#run_experiment_hpc.py

# from src.egret.egret.models.unit_commitment import _solve_unit_commitment
from pyomo.environ import Objective, value
from egret.common.log import logger as egret_logger
from pcm.data_manager.data_main import DataManager
from pcm.market_manager.market_main import MarketSimulator
from RH_utils import run_RH, save_solution_to_csv
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
import logging
import time
import argparse
import json
import yaml
import os

egret_logger.setLevel(logging.ERROR)

#----------------Dirs

#dir with this script
BENCHMARK_DIR = Path(__file__).resolve().parent #quest_pcm/RH_benchmark/

# QuESt PCM root dir
PROJECT_ROOT  = BENCHMARK_DIR.parent

#Experiment files and output dirs
MANIFEST_PATH = BENCHMARK_DIR / "experiment_manifest.csv"
RUNS_DIR      = BENCHMARK_DIR / "runs"

#QuESt PCM data and config
DATA_DIR   = PROJECT_ROOT / "Data"
CONFIG_DIR = PROJECT_ROOT / "config"


#----------------Functions

def get_rh_window_mode(run):
    mode = run.get("rh_window_mode", "fixed")
    if pd.isna(mode) or not str(mode).strip():
        return "fixed"
    return str(mode).strip().lower()


def build_run_config(run_id, manifest):

    # Get run specs from experiment manifest
    print("Running experiment with run_id:", run_id)
    run = manifest.loc[manifest["run_id"] == run_id].iloc[0] # extracts experiment row as a series
    print("Run configuration:", run)
    
    config = { 
      "run_id" : run_id, 
      "system" : run["system"],
      "simulation_start" : str(run["start_date"]),
      "horizon_length"   : int(run["horizon_length"]),
      "solve_method"     : str(run["solve_method"]),
      }
      
    if run["solve_method"] == "RH":
        rh_window_mode = get_rh_window_mode(run)
        config["rh_window_mode"] = rh_window_mode
        config["fix_step_hours"] = int(run["F"])
        if rh_window_mode == "fixed":
            config["(F,L)"] = (int(run["F"]), int(run["L"])),
            config["relax_l"] = bool(run["relax_l"])
        else:
            config["relax_l"] = None
      
    config["mipgap"] = float(run["mipgap"]),
    config["seed"]   = int(run["seed"]),
      
    return config
    

def make_run_config_yaml(run_dir, base_yaml, mipgap, start_date, end_date, system):
    run_yaml = run_dir / f"{system}_config.yaml"

    with open(base_yaml, "r") as f:
        quest_config = yaml.safe_load(f)

    quest_config["start_date"] = (start_date.strftime("%m/%d/%Y") if isinstance(start_date, datetime) else str(start_date))
    quest_config["end_date"]   = (end_date.strftime("%m/%d/%Y")  if isinstance(end_date, datetime)  else str(end_date))

    # Convert np.float64 to a normal Python float
    quest_config["mipgap"] = float(mipgap)

    with open(run_yaml, "w") as f:
        yaml.safe_dump(quest_config, f, sort_keys=False, default_flow_style=False)

    return run_yaml


def run_quest_default(md_full, simulator, input_manager, mipgap, seed, 
        run_dir=None, # directory to save lazy  (quest default solve algorithm)
        ): 

    from pcm.result_manager.result_main import ResultManager

    t_build = time.perf_counter()
    lazy_model = simulator.egret_uc_model_generator(md_full, ptdf_options={"lazy": True}) 
    model_build_time = time.perf_counter() - t_build

    # Solve
    mod_sol, solve_results, _ = simulator.egret_uc_solver(
        lazy_model, 
        solver="gurobi", 
        mipgap=mipgap, 
        timelimit=None,
        solver_tee=True, 
        solver_options={"Seed": seed},
        symbolic_solver_labels=False, solve_method_options=None, relaxed=False)

    gurobi_time = lazy_model._lazy_ptdf_gurobi_time
    solve_non_gurobi_time = solve_results.egret_metasolver["non_gurobi_time"]

    print("Solve times according to Gurobi:", gurobi_time)

    #extract objective value and commitment
    t_extract = time.perf_counter()
    obj_val   = value(next(lazy_model.component_data_objects(Objective, active=True)))
    fixed_sol = extract_quest_commitment(lazy_model)
    extraction_time = time.perf_counter() - t_extract

    #Save commitment
    save_solution_to_csv(fixed_sol, run_dir / "outputs" / "LAZY_solution.csv")

    #save quest market results
    lazy_md = simulator.egret_uc_result_exporter(lazy_model, relaxed=False)
    simulator.DA_result_dict = {input_manager.start_date.date(): lazy_md}
    simulator.data_obj.config["simulate_DA_only"] = True
    ResultManager(simulator, run_dir / "outputs" / "market_results_LAZY").export_results()

    return {"OFV": obj_val, 
    "build_time": model_build_time,
    "solve_time": None, "t_dispatch_build": None, "t_dispatch_solve": None,
    "gurobi_solve_time": gurobi_time,
    "non_gurobi_time": model_build_time + solve_non_gurobi_time + extraction_time}


def extract_quest_commitment(model):

    times = list(model.TimePeriods)

    fixed_sol = {"UnitOn": {}, "UnitStart": {}, "UnitStop": {} ,"InputStorage": {}, "OutputStorage": {}, "RegulationOn": {}} 

    for name in fixed_sol: 
        if not hasattr(model, name):
            continue

        var = getattr(model,name)

        if name in ("UnitOn", "UnitStart", "UnitStop"):
            fixed_sol[name] = {(g, t): int(round(value(var[g, t]))) for g in model.ThermalGenerators for t in times}
        elif name in ("InputStorage", "OutputStorage"):
            fixed_sol[name] = {(b, t): int(round(value(var[b, t]))) for b in model.GESS_Storage for t in times}
        elif name == "RegulationOn":
            fixed_sol[name] = {idx: int(round(value(var[idx]))) for idx in var}

    return fixed_sol


def run_rolling_horizon(md_full, F, L, simulator, input_manager, RH_opt_gap=0.01, relax_lookahead=False, seed=None, run_dir=None, window_mode="fixed"):

    from pcm.result_manager.result_main import ResultManager

    rh_model, _, fixed_sol, res, gurobi_time = run_RH(
        md_full, F=F, L=L, simulator=simulator, RH_opt_gap=RH_opt_gap, solver_options={"Seed": seed}, lazy_ptdf=False, cache_ptdf=True, relax_lookahead=relax_lookahead, window_mode=window_mode)

    print("Solve times according to Gurobi:", gurobi_time)

    #save stitched RH binaries
    save_solution_to_csv(fixed_sol, run_dir / "outputs" / "RH_solution.csv")

    #save quest market results
    rh_md = simulator.egret_uc_result_exporter(rh_model, relaxed=False)
    simulator.DA_result_dict = {input_manager.start_date.date(): rh_md}
    simulator.data_obj.config["simulate_DA_only"] = True
    ResultManager(simulator, run_dir / "outputs" / "market_results_RH").export_results()
    
    return {
        "OFV": res["rh_objective"], 
        "build_time": res["rh_build_time"], 
        "solve_time": res["rh_solve_time"], 
        "t_dispatch_build": res["t_dispatch_build"], 
        "t_dispatch_solve": res["t_dispatch_solve"], 
        "gurobi_solve_time": gurobi_time,
        "non_gurobi_time": res["non_gurobi_time"]
    }


def execute_experiment(run, md_full, input_manager, simulator, run_dir, rh_window_mode="fixed"):

    method = run["solve_method"] # get solve method, mipgap and seed from the run configuration (matrix row)
    mipgap = run["mipgap"]
    seed   = int(run["seed"])

    if method == "LAZY":
        results = run_quest_default(md_full, simulator, input_manager, mipgap, seed, run_dir=run_dir)

    elif method == "RH":
        lookahead_hours = None if pd.isna(run["L"]) else int(run["L"])
        relax_lookahead = (
            True if rh_window_mode == "remaining_horizon"
            else bool(run["relax_l"])
        )
        results = run_rolling_horizon(
            md_full, 
            F=int(run["F"]), L=lookahead_hours, simulator=simulator, input_manager=input_manager,
            RH_opt_gap=mipgap, 
            seed=seed,
            relax_lookahead=relax_lookahead,
            run_dir=run_dir,
            window_mode=rh_window_mode)

    return results


def main(): 

    # ------ Read command-line arguments --------
    parser = argparse.ArgumentParser()
    parser.add_argument("--run_id", required=True)
    args = parser.parse_args()

    run_id = args.run_id


    # ----- Read manifest & get run configuration ------
    manifest = pd.read_csv(MANIFEST_PATH, dtype={"run_id": str})
    run      = manifest.loc[manifest["run_id"] == run_id].iloc[0] # extracts experiment row as a series
    system   = run["system"]
    rh_window_mode = get_rh_window_mode(run)
    if rh_window_mode not in ("fixed", "remaining_horizon"):
        raise ValueError(f"Unknown RH window mode in manifest: {rh_window_mode}")
    if rh_window_mode != "fixed":
        if run["solve_method"] != "RH":
            raise ValueError("Non-default RH window mode applies only to RH experiments.")
        if not pd.isna(run["L"]):
            raise ValueError(
                "remaining_horizon mode requires L=N/A; the window extends to "
                "the end of the planning horizon."
            )
        if not pd.isna(run["relax_l"]):
            raise ValueError(
                "remaining_horizon mode requires relax_l=N/A; future binaries "
                "are relaxed automatically."
            )

    # ----- Create run directory if it doesnt exist -----
    run_dir = RUNS_DIR / run_id
    if rh_window_mode != "fixed":
        run_dir = run_dir / rh_window_mode
    run_dir.mkdir(parents=True, exist_ok=True)
    outputs = run_dir / "outputs"


    # ----- Prepare run-specific config ------------
    run_config = build_run_config(run_id, manifest)
    run_config["run_directory"] = str(run_dir)
    with open(run_dir / "run_config.json", "w") as f:
      json.dump(run_config, f, indent=4)


    # ----- Create QuESt-PCM-specific YAML config------ 
    planning_horizon = int(run["horizon_length"])
    if planning_horizon <= 0:
        raise ValueError(f"Planning horizon must be positive, got {planning_horizon}.")
    date     = datetime.strptime(run["start_date"], "%m/%d/%Y")
    calendar_days = (planning_horizon + 23) // 24
    sim_end_date = date + timedelta(days=calendar_days - 1)

    run_yaml = make_run_config_yaml(
        run_dir,
        CONFIG_DIR / "GMLC_config.yaml",
        run["mipgap"],
        run["start_date"],
        sim_end_date,
        system,
    )


    # ------------ initialize QuESt ----------
    input_manager = DataManager( str(DATA_DIR / system), str(run_yaml))
    input_manager.export_input_json()

    simulator = MarketSimulator(input_manager)
    simulator.create_DA_RT_models()
    all_time_keys = simulator.DA_model.data["system"]["time_keys"]
    if len(all_time_keys) < planning_horizon:
        raise ValueError(
            f"Requested {planning_horizon} DA hours, but input data provides only "
            f"{len(all_time_keys)}."
        )
    md_full = simulator.DA_model.clone_at_time_keys(
        all_time_keys[:planning_horizon]
    )
    simulator.DA_model = md_full
    md_full.data["current_market"] = "DA"

    n_hours = len(md_full.data["system"]["time_keys"])
    md_full.data["system"]["timestamp"] = [f"{hour % 24:02d}:00" for hour in range(n_hours)]


    # ----- execute experiment & save results -----
    results = execute_experiment(
        run, md_full, input_manager, simulator, run_dir, rh_window_mode
    )

    results_config = {"run_id": run_id, "rh_window_mode": rh_window_mode, "status": "completed", "slurm_job_id": os.environ.get("SLURM_JOB_ID"), "results": results}
    with open(run_dir / "results.json", "w") as f:
        json.dump(results_config, f, indent=4)


if __name__ == "__main__":
    main()




