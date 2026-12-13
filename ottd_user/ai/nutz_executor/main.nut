/* Nutz Executor AI - builds a blueprint placed in the world as signs.
 *
 * Sign protocol (placed by Python via nutz_bridge GS, or directly by a
 * sandbox bootstrap GS):
 *   NUTZ:bp:<job>:S:fr=<tile>:eg=<id>   placed at station-A tile
 *   NUTZ:bp:<job>:E:fr=<tile>           placed at station-B tile
 *   NUTZ:bp:<job>:W:<n>                 placed at every road-path tile
 *   NUTZ:bp:<job>:D:fr=<tile>           placed at depot tile
 *
 * Uses SuperLib RoadBuilder for route construction and Pathfinder.Road
 * for pathfinding. The libraries handle slopes, water (auto-bridge),
 * tunnels, and obstacles end-to-end.
 *
 * Cleanup rule: on any phase failure, undo what we built (stations,
 * road, vehicle, depot) AND remove any NUTZ:bp:* signs we own.
 *
 * API 14, ASCII only.
 */

import("util.superlib", "SuperLib", 13);
Tile <- SuperLib.Tile;

class NutzExecutorAI extends AIController {
    /* Match RoadAI's SuperLib 13 / Pathfinder.Road 3 dependency versions. */
    _SuperLib       = SuperLib;
    job_id          = -1;
    eng_choice      = -1;
    stn_a_tile      = -1;
    stn_a_front     = -1;
    stn_b_tile      = -1;
    stn_b_front     = -1;
    depot_tile      = -1;
    depot_front     = -1;
    /* Track what we built so we can undo on abort. */
    built_stn_a     = false;
    built_stn_b     = false;
    built_depot     = false;
    built_vehicle   = -1;
    phase           = "wait";
    last_log        = "";
    routes_built    = 0;
    processed_actions  = null;
    result_pending_ack = false;
    grow_cursor     = 0;
    last_err_short  = "";
    /* Most recent Log() line. AILog goes nowhere on a macOS .app, so on
     * abort this is the only description of what actually failed. */
    last_log_msg    = "";
    /* Cached AICargo id of the passenger cargo. -1 until first lookup. */
    pax_cargo_id    = -1;
    /* Cached bus-stop coverage radius. 0 until first lookup. */
    pax_radius      = 0;

    function Start() {
        AICompany.SetName("Nutz Executor");
        AICompany.SetPresidentName("Blueprint Builder");
        AIRoad.SetCurrentRoadType(AIRoad.ROADTYPE_ROAD);
        
        this.processed_actions = {};

        while (true) {
            this.Drain();
            this.ProcessOneAction();
            this.Sleep(40);
        }
    }

    function Drain() {
        while (AIEventController.IsEventWaiting()) {
            AIEventController.GetNextEvent();
        }
    }

    function Log(s) {
        this.last_log_msg = s;
        if (s != this.last_log) { AILog.Info(s); this.last_log = s; }
    }

    /* Execute Action */
    function ExecuteAction(a) {
        if (a == null || !a.rawin("id") || !a.rawin("op")) {
            return {ok = false, error = "missing action id or op"};
        }

        local ok = false;
        local result = {ok = false};

        switch (a["op"]) {
            case "build_road_segment":
                if (!AIMap.IsValidTile(a["from"]) ||
                    !AIMap.IsValidTile(a["to"]) ||
                    AIMap.DistanceManhattan(a["from"], a["to"]) != 1) {
                    return {ok = false, error = "road endpoints must be adjacent valid tiles"};
                }
                ok = AIRoad.BuildRoad(a["from"], a["to"]);
                break;

            case "build_road_route":
                if (!AIMap.IsValidTile(a["from"]) ||
                    !AIMap.IsValidTile(a["to"])) {
                    return {ok = false, error = "invalid road route endpoint"};
                }
                local road_builder = this._SuperLib.RoadBuilder();
                road_builder.Init(a["from"], a["to"], false, 500);
                local route_result = road_builder.ConnectTiles();
                if (route_result != this._SuperLib.RoadBuilder.CONNECT_SUCCEEDED) {
                    return {
                        ok = false,
                        error = "RoadBuilder.ConnectTiles failed with result " + route_result
                    };
                }
                return {ok = true};

            case "build_bus_stop":
                if (!AIMap.IsValidTile(a["tile"]) ||
                    !AIMap.IsValidTile(a["front"])) {
                    return {ok = false, error = "invalid stop tile"};
                }
                ok = AIRoad.BuildRoadStation(
                    a["tile"], a["front"],
                    AIRoad.ROADVEHTYPE_BUS,
                    AIStation.STATION_NEW
                );
                break;

            case "build_depot":
                ok = AIRoad.BuildRoadDepot(a["tile"], a["front"]);
                break;

            case "expand_bus_stop":
                if (!AIMap.IsValidTile(a["tile"]) ||
                    !AIMap.IsValidTile(a["front"])) {
                    return {ok = false, error = "invalid stop tile"};
                }
                ok = AIRoad.BuildRoadStation(
                    a["tile"], a["front"],
                    AIRoad.ROADVEHTYPE_BUS,
                    a["station"]
                );
                break;

            case "remove_bus_stop":
                if (!AIMap.IsValidTile(a["tile"])) {
                    return {ok = false, error = "invalid stop tile"};
                }
                ok = AIRoad.RemoveRoadStation(a["tile"]);
                break;

            case "remove_depot":
                if (!AIMap.IsValidTile(a["tile"])) {
                    return {ok = false, error = "invalid depot tile"};
                }
                ok = AIRoad.RemoveRoadDepot(a["tile"]);
                break;

            case "set_loan":
                ok = AICompany.SetLoanAmount(a["loan"]);
                break;

            case "build_road_bridge":
                if (!AIMap.IsValidTile(a["from"]) ||
                    !AIMap.IsValidTile(a["to"]) ||
                    !AIBridge.IsValidBridge(a["bridge_type"])) {
                    return {ok = false, error = "invalid bridge type or endpoint"};
                }
                ok = AIBridge.BuildBridge(
                    AIVehicle.VT_ROAD,
                    a["bridge_type"],
                    a["from"],
                    a["to"]
                );
                break;

            case "build_road_tunnel":
                if (!AIMap.IsValidTile(a["tile"])) {
                    return {ok = false, error = "invalid tunnel entrance tile"};
                }
                ok = AITunnel.BuildTunnel(AIVehicle.VT_ROAD, a["tile"]);
                break;

            case "buy_bus":
                if (!AIEngine.IsBuildable(a["engine"])) {
                    return {ok = false, error = "engine is not buildable"};
                }
                local vehicle = AIVehicle.BuildVehicle(a["depot"], a["engine"]);
                if (!AIVehicle.IsValidVehicle(vehicle)) {
                    return {ok = false, error = AIError.GetLastErrorString()};
                }
                return {ok = true, vehicle = vehicle};

            case "clone_bus":
                local cloned_vehicle = AIVehicle.CloneVehicle(
                    a["depot"], a["vehicle"], true
                );
                if (!AIVehicle.IsValidVehicle(cloned_vehicle)) {
                    return {ok = false, error = AIError.GetLastErrorString()};
                }
                return {ok = true, vehicle = cloned_vehicle};

            case "add_full_load_order":
                if (!AIStation.IsValidStation(a["station"])) {
                    return {ok = false, error = "invalid station ID"};
                }
                ok = AIOrder.AppendOrder(
                    a["vehicle"], AIStation.GetLocation(a["station"]), AIOrder.OF_FULL_LOAD
                );
                break;

            case "start_stop_vehicle":
                ok = AIVehicle.StartStopVehicle(a["vehicle"]);
                break;

            case "send_vehicle_to_depot":
                ok = AIVehicle.SendVehicleToDepot(a["vehicle"]);
                break;

            case "sell_vehicle":
                ok = AIVehicle.SellVehicle(a["vehicle"]);
                break;

            default:
                return {ok = false, error = "unsupported action"};
        }

        if (!ok) {
            return {ok = false, error = AIError.GetLastErrorString()};
        }
        return {ok = true};
    }

    function ProcessOneAction() {
        local a = this.ReadNextAction();
        if (a == null) {
            if (this.result_pending_ack) {
                AICompany.SetPresidentName("Blueprint Builder");
                AICompany.SetName("Nutz Executor");
                this.result_pending_ack = false;
            }
            return;
        }

        local key = "" + a["id"];
        if (key in this.processed_actions) {
            this.PublishActionResult(a["id"], this.processed_actions[key]);
            return;
        }

        local result = this.ExecuteAction(a);
        this.processed_actions[key] <- result;
        this.PublishActionResult(a["id"], result);
    }

    function ReadNextAction() {
        local headers = {};
        local params = {};

        foreach (sid, _ in AISignList()) {
            local name = AISign.GetName(sid);
            if (name == null) continue;

            local p = this.Split(name, ':');

            if (p.len() == 4 && p[0] == "N" && p[1] == "A") {
                headers[p[2]] <- p[3];
            } else if (p.len() == 5 && p[0] == "N" && p[1] == "P") {
                local value = this.ToInt(p[4]);
                if (value >= 0) {
                    if (!(p[2] in params)) params[p[2]] <- {};
                    params[p[2]][p[3]] <- value;
                }
            }
        }

        // One outstanding action at a time keeps selection and cleanup simple.
        foreach (id, short_op in headers) {
            local op_args = {
                RS = ["from", "to"],
                RT = ["from", "to"],
                BS = ["tile", "front"],
                BD = ["tile", "front"],
                BB = ["depot", "engine"],
                CL = ["depot", "vehicle"],
                OF = ["vehicle", "station"],
                SS = ["vehicle"],
                SD = ["vehicle"],
                SV = ["vehicle"],
                ES = ["tile", "front", "station"],
                RB = ["tile"],
                RD = ["tile"],
                LN = ["loan"],
                BR = ["bridge_type", "from", "to"],
                TN = ["tile"]
            };

            local wire_args = {
                RS = ["f", "t"],
                RT = ["f", "t"],
                BS = ["t", "f"],
                BD = ["t", "f"],
                BB = ["d", "e"],
                CL = ["d", "v"],
                OF = ["v", "s"],
                SS = ["v"],
                SD = ["v"],
                SV = ["v"],
                ES = ["t", "f", "s"],
                RB = ["t"],
                RD = ["t"],
                LN = ["l"],
                BR = ["b", "f", "t"],
                TN = ["t"]
            };

            local op_names = {
                RS = "build_road_segment",
                RT = "build_road_route",
                BS = "build_bus_stop",
                BD = "build_depot",
                BB = "buy_bus",
                CL = "clone_bus",
                OF = "add_full_load_order",
                SS = "start_stop_vehicle",
                SD = "send_vehicle_to_depot",
                SV = "sell_vehicle",
                ES = "expand_bus_stop",
                RB = "remove_bus_stop",
                RD = "remove_depot",
                LN = "set_loan",
                BR = "build_road_bridge",
                TN = "build_road_tunnel"
            };

            if (!(short_op in op_args)) {
                return {id = id, op = short_op}; // Executor reports unsupported op
            }

            if (!(id in params)) continue;

            local args = {};
            local complete = true;
            foreach (index, key in op_args[short_op]) {
                local wire_key = wire_args[short_op][index];
                if (!(wire_key in params[id])) {
                    complete = false;
                    break;
                }
                args[key] <- params[id][wire_key];
            }
            if (!complete) continue;

            local action = {id = id, op = op_names[short_op]};
            foreach (key, value in args) action[key] <- value;
            return action;
        }

        return null;
    }

    function PublishActionResult(id, result) {
        local status = (result != null && result.rawin("ok") && result.ok) ? 1 : 0;
        local code = 0;
        local value = -1;

        if (!status) {
            code = 1;
            AICompany.SetPresidentName("Nutz: " + this.GetActionError(result));
        } else if (result.rawin("vehicle")) {
            value = result.vehicle;
            AICompany.SetPresidentName("Blueprint Builder");
        } else {
            AICompany.SetPresidentName("Blueprint Builder");
        }

        // Keep IDs and values within the compact format the GameScript parses.
        local report = "N:R:" + id + ":" + status + ":" + code + ":" + value;
        if (report.len() > 31) {
            AILog.Error("Action result does not fit company-name mailbox: " + report);
            return;
        }
        AICompany.SetName(report);
        this.result_pending_ack = true;
    }

    function GetActionError(result) {
        local error = null;
        if (result != null && result.rawin("error")) error = result.error;
        if (error == null || typeof error != "string" || error.len() == 0) {
            return "Executor action failed";
        }
        if (error.len() > 25) return error.slice(0, 22) + "...";
        return error;
    }

    function Split(s, sep) {
        local out = [];
        local cur = "";
        for (local i = 0; i < s.len(); i++) {
            local ch = s[i];
            if (ch == sep) { out.append(cur); cur = ""; }
            else { cur = cur + ch.tochar(); }
        }
        out.append(cur);
        return out;
    }

    function ToInt(s) {
        if (s == null || s.len() == 0) return -1;
        local neg = false; local i = 0;
        if (s[0] == '-') { neg = true; i = 1; }
        local v = 0;
        for (; i < s.len(); i++) {
            local ch = s[i];
            if (ch < '0' || ch > '9') return -1;
            v = v * 10 + (ch - '0');
        }
        return neg ? -v : v;
    }
}
