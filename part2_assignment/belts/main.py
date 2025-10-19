#!/usr/bin/env python3
import sys
import json
import networkx as nx
from collections import defaultdict

TOL = 1e-9

class BeltsSolver:
    def __init__(self, data):
        self.data = data
        self.nodes = list(self.data.get('nodes', []))
        self.edges = [dict(e) for e in self.data.get('edges', [])]
        for e in self.edges:
            if 'lo' not in e:
                e['lo'] = 0.0
        self.node_caps = {nc['name']: float(nc['cap']) for nc in self.data.get('node_caps', [])}
        self.sources = {s['name']: float(s['supply']) for s in self.data.get('sources', [])}
        self.sink = self.data['sink']['name']
        self.total_supply = sum(self.sources.values())

        self.S_STAR = "__SUPER_SRC__"
        self.T_STAR = "__SUPER_SNK__"

    def _get_maps(self):
        in_map = {}
        out_map = {}
        for v in self.nodes:
            if (v in self.node_caps) and (v not in self.sources) and (v != self.sink):
                in_map[v] = f"{v}__in"
                out_map[v] = f"{v}__out"
            else:
                in_map[v] = v
                out_map[v] = v
        return in_map, out_map

    def solve(self):
        in_map, out_map = self._get_maps()

        # Build reduced capacities (hi - lo) and validate
        mapped_pair_edges = defaultdict(list)
        for idx, e in enumerate(self.edges):
            u = e['from']
            v = e['to']
            lo = float(e.get('lo', 0.0))
            hi = float(e['hi'])
            if hi + TOL < lo:
                return {"status": "error", "message": f"edge {u}->{v} has hi < lo"}
            reduced = hi - lo
            u_m = out_map[u]
            v_m = in_map[v]
            mapped_pair_edges[(u_m, v_m)].append({
                "idx": idx, "from": u, "to": v, "lo": lo, "hi": hi, "reduced": reduced
            })

        # Compute B(v) = sum lo_in - sum lo_out
        B = defaultdict(float)
        for e in self.edges:
            lo = float(e.get('lo', 0.0))
            B[e['to']] += lo
            B[e['from']] -= lo

        # R(v) = B(v) + supply(v) - demand(v)
        R = {}
        for v in self.nodes:
            supply = float(self.sources.get(v, 0.0))
            demand = float(self.total_supply if v == self.sink else 0.0)
            R[v] = B[v] + supply - demand

        G = nx.DiGraph()
        mapped_nodes = set(in_map.values()) | set(out_map.values())
        for mn in mapped_nodes:
            G.add_node(mn)
        for v, cap in self.node_caps.items():
            if in_map[v] != out_map[v]:
                G.add_edge(in_map[v], out_map[v], capacity=float(cap))
        for (u_m, v_m), orig_list in mapped_pair_edges.items():
            total_red = sum(item["reduced"] for item in orig_list)
            G.add_edge(u_m, v_m, capacity=float(total_red))

        G.add_node(self.S_STAR)
        G.add_node(self.T_STAR)
        total_pos = 0.0
        for v in self.nodes:
            r = R[v]
            u_in = in_map[v]
            u_out = out_map[v]
            if r > TOL:
                G.add_edge(self.S_STAR, u_in, capacity=float(r))
                total_pos += r
            elif r < -TOL:
                G.add_edge(u_out, self.T_STAR, capacity=float(-r))

        try:
            flow_val, flow_dict = nx.maximum_flow(G, self.S_STAR, self.T_STAR,
                                                  capacity='capacity',
                                                  flow_func=nx.algorithms.flow.preflow_push)
        except Exception as exc:
            return {"status": "error", "message": f"maxflow error: {exc}"}

        if abs(flow_val - total_pos) > 1e-9:
            return self._format_infeasible(G, flow_val, total_pos, flow_dict, in_map, out_map, mapped_pair_edges)

        orig_flow_primes = [0.0] * len(self.edges)
        for (u_m, v_m), orig_list in mapped_pair_edges.items():
            fprime = float(flow_dict.get(u_m, {}).get(v_m, 0.0))
            total_red = sum(item["reduced"] for item in orig_list)
            if total_red > TOL:
                for item in orig_list:
                    share = (item["reduced"] / total_red) * fprime
                    orig_flow_primes[item["idx"]] = share
            else:
                for item in orig_list:
                    orig_flow_primes[item["idx"]] = 0.0

        final_flows = []
        for idx, e in enumerate(self.edges):
            f = orig_flow_primes[idx] + float(e.get('lo', 0.0))
            if f > TOL:
                final_flows.append({"from": e['from'], "to": e['to'], "flow": float(f)})

        final_flows.sort(key=lambda x: (x['from'], x['to']))
        return {"status": "ok", "max_flow_per_min": float(self.total_supply), "flows": final_flows}

    def _format_infeasible(self, G, flow_val, required, flow_dict, in_map, out_map, mapped_pair_edges):
        cut_value, (S_set, T_set) = nx.minimum_cut(G, self.S_STAR, self.T_STAR,
                                                   capacity='capacity',
                                                   flow_func=nx.algorithms.flow.preflow_push)
        reachable_original = set()
        for mn in S_set:
            if mn in (self.S_STAR, self.T_STAR):
                continue
            if '__' in mn:
                base = mn.split('__', 1)[0]
            else:
                base = mn
            reachable_original.add(base)
        cut_reachable = sorted(reachable_original)

        deficit = float(required - flow_val)

        tight_nodes = []
        for v in sorted(self.nodes):
            if v not in reachable_original:
                continue
            if in_map[v] == out_map[v]:
                continue
            u_m = in_map[v]
            v_m = out_map[v]
            cap = float(G[u_m][v_m]['capacity']) if G.has_edge(u_m, v_m) else 0.0
            flow_on_edge = float(flow_dict.get(u_m, {}).get(v_m, 0.0))
            if cap - flow_on_edge <= TOL:
                tight_nodes.append(v)

        tight_edges = []
        for (u_m, v_m), orig_list in mapped_pair_edges.items():
            if (u_m in S_set) and (v_m not in S_set):
                cap = float(G[u_m][v_m]['capacity']) if G.has_edge(u_m, v_m) else 0.0
                flow_on_mapped = float(flow_dict.get(u_m, {}).get(v_m, 0.0))
                if cap - flow_on_mapped <= TOL:
                    for item in orig_list:
                        tight_edges.append({
                            "from": item["from"],
                            "to": item["to"],
                            "flow_needed": float(deficit)
                        })

        return {
            "status": "infeasible",
            "cut_reachable": cut_reachable,
            "deficit": {
                "demand_balance": deficit,
                "tight_nodes": sorted(tight_nodes),
                "tight_edges": tight_edges
            }
        }


def main():
    try:
        input_data = json.load(sys.stdin)
        solver = BeltsSolver(input_data)
        out = solver.solve()
        print(json.dumps(out, indent=2))
    except Exception as e:
        print(json.dumps({"status": "error", "message": str(e), "type": type(e).__name__}, indent=2))


if __name__ == "__main__":
    main()
