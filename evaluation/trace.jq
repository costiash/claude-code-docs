# jq -s -r --arg trial upgrade-full -f evaluation/trace.jq one-stream.jsonl
# Emit counts only. Keep the text, local paths and task IDs private.
def result_bytes:
  .content | if type == "string" then utf8bytelength
             else [.[].text? // "" | utf8bytelength] | add // 0 end;
def payload($child):
  [.[] | select(.type == "user" and ((.parent_tool_use_id != null) == $child))
   | .message.content | arrays | .[] | select(.type == "tool_result") | result_bytes]
  | add // 0;
def expected_agents:
  ($trial | split("-")) as $id
  | {upgrade: "migration-guide", research: "docs-researcher",
     audit: "config-auditor", unlock: "feature-scout"}[$id[0]] as $role
  | if $role == null or ($id | length) != 2 then error("unknown trial")
    elif $id[1] == "inline" then []
    elif $id[1] == "full" then ["live-docs:" + $role, "live-docs:fact-checker"]
    else error("unknown condition") end;

# Foreground calls are serial. Bind each run-* invocation to its start and
# completion before trusting either agent name or the interval it occupied.
def nonempty_id: type == "string" and length > 0;
def task_windows($agents):
  [.[] | select(.type == "assistant") | .pos as $pos | .message.content | arrays | .[]
   | select(.type == "tool_use" and .name == "Skill")
   | select(.input.skill | strings | startswith("live-docs:run-")) | . + {$pos}] as $calls
  | [.[] | select(.type == "system" and .subtype == "task_started")] as $starts
  | [.[] | select(.type == "system" and .subtype == "task_notification")] as $ends
  | if ($calls | map(.input.skill)) != ($agents | map(sub("^live-docs:"; "live-docs:run-")))
       or ($starts | map(.subagent_type)) != $agents or ($ends | length) != ($agents | length)
       or ($starts | map(.task_id) | unique | length) != ($agents | length)
       or ($calls | map(.id) | unique | length) != ($agents | length)
    then error("unexpected skill or agent route, retain and review separately") else . end
  | [range($agents | length) as $i
     | $calls[$i] as $call | $starts[$i] as $start | $ends[$i] as $finish
     | if ($call.id | nonempty_id) and ($start.task_id | nonempty_id)
          and $call.id == $start.tool_use_id and $call.id == $finish.tool_use_id
          and $start.task_id == $finish.task_id and $finish.status == "completed"
          and ($i == 0 or $ends[$i-1].pos < $call.pos)
          and $call.pos < $start.pos and $start.pos < $finish.pos
       then {start: $start.pos, end: $finish.pos}
       else error("incomplete or out-of-order task, retain and review separately") end];

# The plugin's stop hooks emit either nothing or a JSON block decision.
# Missing or failed checks must not become zero corrections.
def block_count:
  if .outcome != "success" or .exit_code != 0 or (.output | type) != "string" then null
  elif .output == "" then 0
  elif (try (.output | fromjson | .decision == "block" and (.reason | test("\\S"))) catch false) then 1
  else null end;

def blocks($event; $windows):
  [.[] | select(.type == "system" and .hook_event == $event)
   | select(.subtype == "hook_started" or .subtype == "hook_response")] as $hooks
  | [$windows[] as $w
     | [$hooks[] | select($w.start < .pos and .pos < $w.end)] as $part
     | if ($part | length) == 0 then null
       else range(0; $part | length; 2) as $i
         | $part[$i] as $begin | $part[$i+1] as $response
         | if $begin.subtype == "hook_started" and $response.subtype == "hook_response"
              and ($begin.hook_id | nonempty_id) and $begin.hook_id == $response.hook_id
           then $response | block_count else null end
       end] as $counts
  | if any($counts[]; . == null) or ($counts | length) * 2 != ($hooks | length)
       or ($hooks | map(.hook_id) | unique | length) != ($counts | length)
    then "unavailable" else $counts | add // 0 end;

[.[] | select(.type == "result")] as $results
| $results[0] as $result
| if ($results | length) != 1 or .[-1].type != "result"
     or $result.is_error != false or $result.subtype != "success"
     or ($result.duration_ms | type) != "number" or $result.duration_ms <= 0
     or ($result.permission_denials | type) != "array"
  then error("incomplete trial, retain and review separately") else . end
| expected_agents as $agents
| to_entries | map(.value + {pos: .key})
| task_windows($agents) as $windows
| (if $windows == [] then
     if any(.[]; .type == "system" and (.hook_event == "Stop" or .hook_event == "SubagentStop")
                 and (.subtype == "hook_started" or .subtype == "hook_response"))
     then error("unexpected verification hook in inline trial, retain and review separately")
     else [0, 0] end
   else [blocks("SubagentStop"; $windows), blocks("Stop"; [{start: $windows[-1].end, end: .[-1].pos}])]
   end) as $checks
| [$trial, $result.duration_ms, payload(false), payload(true), ($result.permission_denials | length),
   $checks[], ($agents | join(",") | if . == "" then "-" else . end)] | @tsv
