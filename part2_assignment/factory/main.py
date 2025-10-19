import sys
import json
import numpy as np
from scipy.optimize import linprog

class FactorySolver:
    def __init__(self, data):
        self.data = data
        
        self.recipes = sorted(list(self.data['recipes'].keys()))
        self.machine_types = sorted(list(self.data['machines'].keys()))
        
        self._identify_and_categorize_items()
        
        self.item_map = {name: i for i, name in enumerate(self.items)}
        self.recipe_map = {name: i for i, name in enumerate(self.recipes)}
        
        self.eff_crafts_per_min = self._calculate_eff_crafts()
        self.prod_multipliers = self._get_prod_multipliers()
        self.tol = 1e-6

    def solve(self):
        c = self._build_objective_function()

        A_ub, b_ub, row_info = self._build_inequality_constraints()
        A_eq, b_eq = self._build_equality_constraints()
        bounds = (0, None)
        result = linprog(c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method='highs')

        if result.success:
            return self._format_success_output(result.x)
        
        max_info = self._maximize_target(A_ub, b_ub)
        if not max_info['success']:
            return {"status": "infeasible", "max_feasible_target_per_min": 0.0, "bottleneck_hint": []}
        hints = self._bottleneck_hints(max_info['result'], row_info, A_ub, b_ub)
        return {"status": "infeasible", "max_feasible_target_per_min": float(max_info['max_target']), "bottleneck_hint": hints}
    
    def _build_objective_function(self):
        c = np.zeros(len(self.recipes))
        for r_idx, recipe_name in enumerate(self.recipes):
            c[r_idx] = 1.0 / self.eff_crafts_per_min[recipe_name]
        return c

    def _build_equality_constraints(self):
        """Builds matrices for item balance equations (intermediates and target)."""
        # Items to be balanced: the target item plus all intermediates
        items_to_balance = self.intermediate_items + [self.data['target']['item']]
        # Remove duplicates if target item is also an intermediate
        items_to_balance = sorted(list(set(items_to_balance)))
        
        num_eq_constraints = len(items_to_balance)
        num_recipes = len(self.recipes)
        
        A_eq = np.zeros((num_eq_constraints, num_recipes))
        b_eq = np.zeros(num_eq_constraints)

        for i, item_name in enumerate(items_to_balance):
            for r_idx, recipe_name in enumerate(self.recipes):
                recipe = self.data['recipes'][recipe_name]
                # Net production = production - consumption
                output_val = recipe['out'].get(item_name, 0) * self.prod_multipliers[recipe_name]
                input_val = recipe['in'].get(item_name, 0)
                A_eq[i, r_idx] = output_val - input_val

            if item_name == self.data['target']['item']:
                b_eq[i] = self.data['target']['rate_per_min']
            else:
                b_eq[i] = 0
        
        return A_eq, b_eq

    def _build_inequality_constraints(self):
        """Builds matrices for machine caps and all raw material constraints."""
        num_machine_constraints = len(self.machine_types)
        num_raw_supply_constraints = len(self.raw_items)
        # Add a constraint per raw item to prevent net production
        num_raw_net_prod_constraints = len(self.raw_items)
        num_recipes = len(self.recipes)
        
        total_constraints = num_machine_constraints + num_raw_supply_constraints + num_raw_net_prod_constraints
        A_ub = np.zeros((total_constraints, num_recipes))
        b_ub = np.zeros(total_constraints)
        row_info = []

        # Machine capacity constraints
        for m_idx, machine_type in enumerate(self.machine_types):
            for r_idx, recipe_name in enumerate(self.recipes):
                if self.data['recipes'][recipe_name]['machine'] == machine_type:
                    A_ub[m_idx, r_idx] = 1.0 / self.eff_crafts_per_min[recipe_name]
            b_ub[m_idx] = self.data['limits']['max_machines'].get(machine_type, float('inf'))
            row_info.append({"type": "machine_cap", "name": machine_type})

        # Raw material supply constraints (net consumption <= cap) 
        for raw_idx, raw_item_name in enumerate(self.raw_items):
            constraint_idx = num_machine_constraints + raw_idx
            for recipe_idx, recipe_name in enumerate(self.recipes):
                recipe = self.data['recipes'][recipe_name]
                # Net consumption = consumption - production
                input_val = recipe['in'].get(raw_item_name, 0)
                output_val = recipe['out'].get(raw_item_name, 0) * self.prod_multipliers[recipe_name]
                A_ub[constraint_idx, recipe_idx] = input_val - output_val
            b_ub[constraint_idx] = self.data['limits']['raw_supply_per_min'].get(raw_item_name, float('inf'))
            row_info.append({"type": "raw_net_nonpos", "name": raw_item_name})

        # Raw material net production constraint (net production <= 0) 
        for raw_idx, raw_item_name in enumerate(self.raw_items):
            constraint_idx = num_machine_constraints + num_raw_supply_constraints + raw_idx
            for recipe_idx, recipe_name in enumerate(self.recipes):
                recipe = self.data['recipes'][recipe_name]
                # Net production = production - consumption
                input_val = recipe['in'].get(raw_item_name, 0)
                output_val = recipe['out'].get(raw_item_name, 0) * self.prod_multipliers[recipe_name]
                A_ub[constraint_idx, recipe_idx] = output_val - input_val
            b_ub[constraint_idx] = 0 # Net production must be <= 0
            row_info.append({"type": "raw_cap", "name": raw_item_name})
            
        return A_ub, b_ub, row_info
        
    def _identify_and_categorize_items(self):
        """Finds all unique items and categorizes them as raw, intermediate, or other."""
        all_inputs = set()
        all_outputs = set()
        for recipe in self.data['recipes'].values():
            all_inputs.update(recipe.get('in', {}).keys())
            all_outputs.update(recipe.get('out', {}).keys())
        
        # Raw items are only ever inputs, never outputs
        self.raw_items = sorted(list(all_inputs - all_outputs))
        # Intermediates appear as both inputs and outputs 
        self.intermediate_items = sorted(list(all_inputs.intersection(all_outputs)))
        
        all_item_set = all_inputs.union(all_outputs)
        self.items = sorted(list(all_item_set))

    def _calculate_eff_crafts(self):
        """Calculates effective crafts per minute for each recipe."""
        eff_crafts = {}
        for recipe_name, recipe_data in self.data['recipes'].items():
            machine_type = recipe_data['machine']
            base_speed = self.data['machines'][machine_type]['crafts_per_min']
            time_s = recipe_data['time_s']
            speed_mod = self.data.get('modules', {}).get(machine_type, {}).get('speed', 0)
            eff_crafts[recipe_name] = base_speed * (1 + speed_mod) * 60.0 / time_s
        return eff_crafts

    def _get_prod_multipliers(self):
        """Gets the productivity multiplier for each recipe."""
        prod_mult = {}
        for recipe_name, recipe_data in self.data['recipes'].items():
            machine_type = recipe_data['machine']
            prod_mod = self.data.get('modules', {}).get(machine_type, {}).get('prod', 0)
            prod_mult[recipe_name] = 1 + prod_mod
        return prod_mult
    
    def _maximize_target(self, A_ub, b_ub):
        # maximize net target production
        target_item = self.data.get('target', {}).get('item', None)
        if not target_item:
            return {"success": False}
        c = []
        for r in self.recipes:
            rd = self.data['recipes'][r]
            out_t = rd.get('out', {}).get(target_item, 0.0) * self.prod_multipliers.get(r, 1.0)
            in_t = rd.get('in', {}).get(target_item, 0.0)
            c.append(- (out_t - in_t))
        # equality: all non-raw except target must be balanced
        eq_rows = []
        eq_rhs = []
        for it in self.items:
            if it in self.raw_items or it == target_item:
                continue
            row = []
            for r in self.recipes:
                rd = self.data['recipes'][r]
                out_amt = rd.get('out', {}).get(it, 0.0) * self.prod_multipliers.get(r, 1.0)
                in_amt = rd.get('in', {}).get(it, 0.0)
                row.append(out_amt - in_amt)
            eq_rows.append(row)
            eq_rhs.append(0.0)

        bounds = [(0, None)] * len(self.recipes)
        res = linprog(c=c, A_ub=A_ub, b_ub=b_ub, A_eq=eq_rows if eq_rows else None,
                      b_eq=eq_rhs if eq_rhs else None, bounds=bounds, method='highs')
        if not res.success:
            return {"success": False, "result": res}
        x = res.x
        achieved = 0.0
        for i, r in enumerate(self.recipes):
            rd = self.data['recipes'][r]
            out_t = rd.get('out', {}).get(target_item, 0.0) * self.prod_multipliers.get(r, 1.0)
            in_t = rd.get('in', {}).get(target_item, 0.0)
            achieved += (out_t - in_t) * x[i]
        return {"success": True, "max_target": float(achieved), "result": res}
    
    def _bottleneck_hints(self, res, row_info, A_ub, b_ub):
        hints = []
        if not hasattr(res, 'x') or res.x is None:
            return hints
        slack = getattr(res, 'slack', None)
        if slack is None:
            slack = []
            x = res.x
            for row, b in zip(A_ub, b_ub):
                lhs = sum(row[i] * x[i] for i in range(len(x)))
                slack.append(b - lhs)
        for s, info in zip(slack, row_info):
            if s is None:
                continue
            if s <= max(self.tol, 1e-6):
                if info['type'] == 'machine_cap':
                    hints.append(f"{info['name']} cap")
                elif info['type'] == 'raw_cap':
                    hints.append(f"{info['name']} supply")
                elif info['type'] == 'raw_net_nonpos':
                    hints.append(f"{info['name']} production restriction")
                else:
                    hints.append(info.get('name', 'constraint'))
        out = []
        seen = set()
        for h in hints:
            if h not in seen:
                out.append(h); seen.add(h)
        return out

    def _format_success_output(self, solution_vector):
        """Formats the LP solution into the required JSON structure."""
        per_recipe_crafts = {
            self.recipes[i]: val for i, val in enumerate(solution_vector)
        }
        
        per_machine_counts = {mtype: 0.0 for mtype in self.machine_types}
        for r_idx, recipe_name in enumerate(self.recipes):
            machine_type = self.data['recipes'][recipe_name]['machine']
            machines_used = solution_vector[r_idx] / self.eff_crafts_per_min[recipe_name]
            per_machine_counts[machine_type] += machines_used

        raw_consumption = {raw_item: 0.0 for raw_item in self.raw_items}
        for raw_item_name in self.raw_items:
            net_consumption = 0.0
            for r_idx, recipe_name in enumerate(self.recipes):
                recipe = self.data['recipes'][recipe_name]
                in_val = recipe.get('in', {}).get(raw_item_name, 0)
                out_val = recipe.get('out', {}).get(raw_item_name, 0) * self.prod_multipliers[recipe_name]
                net_consumption += (in_val - out_val) * solution_vector[r_idx]
            raw_consumption[raw_item_name] = net_consumption

        return {
            "status": "ok",
            "per_recipe_crafts_per_min": per_recipe_crafts,
            "per_machine_counts": per_machine_counts,
            "raw_consumption_per_min": raw_consumption
        }

def main():
    try:
        input_data = json.load(sys.stdin)
        solver = FactorySolver(input_data)
        solution = solver.solve()
        print(json.dumps(solution, indent=2))
    except Exception as e:
        error_output = {"status": "error", "message": str(e)}
        print(json.dumps(error_output, indent=2))

if __name__ == "__main__":
    main()