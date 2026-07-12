# MCP example prompts

Once the `intellign` MCP server is connected (Claude Desktop, Claude.ai
connectors, or any MCP client), these prompts exercise each tool:

**Discover what's possible**
> What optimization problem templates does Intellign offer?
> (calls `list_templates`, optionally reads `intellign://capabilities`)

**Solve from a template**
> Get the nurse clinic assignment template, replace the nurses with:
> Ada (triage), Bola (surgery), Chi (cardio) and the clinics with
> ER (needs triage), Theatre (needs surgery), Cardiology (needs cardio),
> then solve it and show me who goes where.
> (calls `get_template` → `create_problem` → `solve_problem`)

**Solve from scratch**
> Create an Intellign problem: assign these 5 support agents to 3 shifts
> maximizing skill match... [paste your data]. Read intellign://schema/spec
> first to get the format right.
> (reads resource → `create_problem` → `solve_problem`)

**Long-running jobs**
> Start solving problem X but don't wait — give me the job id.
> (`solve_problem` with wait=false, then `get_status` / `get_result`)
