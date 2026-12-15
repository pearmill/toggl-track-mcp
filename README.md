# Toggl Track MCP Server

A Model Context Protocol (MCP) server for Toggl Track time tracking integration. This server allows Claude and other MCP clients to interact with your Toggl Track account to manage projects and time entries.

> This server is 100% written by Claude Code, except for BUILD_APP.md, which I wrote to guide the creation of the server
> This has not be extensively tested (honestly, I've barely read the code!) so improvements can definitely be made.

![Claude Code](example.png)

## Features

- **Get Projects**: Retrieve all projects from your Toggl Track account
- **Get Workspaces**: List all workspaces associated with your account
- **Get Time Entries**: Detailed time entries with filtering by date range and project
- **Time Summary**: Aggregated time reports by project with percentages
- **Current Timer**: Check what's currently running and elapsed time
- **Timer Control**: Start new timers and stop current running timers
- **Task Management**: Create and retrieve project tasks with time estimates
- **Search Entries**: Find time entries by description text
- **Smart Prompts**: Pre-built conversation starters for common time tracking queries
- Secure API token authentication
- Formatted, readable output for LLM consumption

## Quick Start

### 1. Get Your Toggl Track API Token

1. Go to your [Toggl Track profile settings](https://track.toggl.com/profile)
2. Copy your API token from the "API Token" section
3. Keep this token handy for the configuration step

### 2. Build the Docker Image

Clone this repository and build the Docker image:

```bash
git clone git@github.com:vontell/toggl-track-mcp.git
cd toggl-track-mcp
docker build -t toggl-track-mcp .
```

### 3. Configure Claude Desktop

Add the server to your Claude Desktop configuration file:

**Location:** `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS)

```json
{
  "mcpServers": {
    "Toggl Track": {
      "command": "docker",
      "args": [
        "run",
        "-i",
        "--rm",
        "-e",
        "TOGGL_API_TOKEN",
        "toggl-track-mcp"
      ],
      "env": {
        "TOGGL_API_TOKEN": "your_api_token_here"
      }
    }
  }
}
```

**Important:** Replace `"your_api_token_here"` with your actual Toggl Track API token.

### 4. Restart Claude Desktop

After updating the configuration, restart Claude Desktop to load the new MCP server.

### 5. Verify Installation

Once restarted, you should be able to ask Claude questions like:
- "What projects do I have in Toggl Track?"
- "Start a timer for 'Code review'"
- "What's my current timer status?"

---

## Hosted Deployment (Cloud Run)

The server can also run as a remote MCP server over streamable HTTP. It switches to HTTP
mode when `PORT` is set (Cloud Run sets it) or `MCP_TRANSPORT=http`. Every request must
carry `MCP_ACCESS_KEY`, either as `Authorization: Bearer <key>` or as `?key=<key>`;
anything else gets a 401. The Toggl token stays server-side in Secret Manager.

```bash
gcloud auth login
TOGGL_API_TOKEN=your_toggl_token ./deploy.sh
```

The script prints the service URL. To use a custom domain, set `DOMAIN=...` and add a DNS-only CNAME to `ghs.googlehosted.com`.

Connect from Claude Code:

```bash
claude mcp add --transport http toggl https://nima-toggl-mcp-434217171731.us-central1.run.app/mcp \
  --header "Authorization: Bearer $(gcloud secrets versions access latest --secret toggl-mcp-access-key)"
```

For claude.ai / Claude Desktop custom connectors (which can't send custom headers), use
`https://nima-toggl-mcp-434217171731.us-central1.run.app/mcp?key=<access key>` as the connector URL.

---

## Development Setup

For development and testing:

### Local Development

Create a virtual environment:

```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Set your API token:

```bash
export TOGGL_API_TOKEN="your_api_token_here"
```

### Testing with MCP Inspector

```bash
mcp dev server.py
```

This opens the MCP Inspector for interactive testing.

## Workspace-wide Tools (everyone's time)

The tools further down read only the token owner's own entries (`/me`). These read the
whole workspace through Toggl's Reports API, so the token must belong to a **workspace
admin**. They return JSON for scheduled jobs. The workspace defaults to
`TOGGL_WORKSPACE_ID`, or else the token owner's default workspace.

| Tool | Returns |
| --- | --- |
| `get_team_time` | Every member's tracked time. `group_by`: `user_client_project_day` (default), `user_client_project`, `user_client`, `user`, `client` or `entry`. Optional `user_ids` / `client_ids` / `project_ids` filters; `compact` moves names into lookup tables. |
| `get_team_hours_summary` | Hours per person per client. Defaults to last full Mon–Sun week. |
| `list_clients` | Every client (active and archived) with ids. |
| `list_workspace_members` | Every member with id, name, email, active, admin, role. |
| `list_projects` | Every project with project and client ids and names. |

Rows carry `user_id`, `user_name`, `email`, `client_id`, `client_name`, `project_id`,
`project_name` and `seconds`. Dates are `YYYY-MM-DD`, inclusive, up to 366 days.
PTO and Sick Day are their own projects. Size guide for 90 days at Pearmill:
`user_client_project` is ~55 KB, by day is ~700 KB (~310 KB with `compact`).

## Available Tools

### `get_projects`

Retrieves all projects from your Toggl Track account with details including:

- Project name
- Workspace ID
- Associated client
- Color coding
- Privacy settings

### `get_workspaces`

Lists all workspaces associated with your Toggl Track account with:

- Workspace name
- Workspace ID

### `get_time_entries`

Get detailed time entries with optional filtering:

- **start_date**: Filter by start date (YYYY-MM-DD format, defaults to 7 days ago)
- **end_date**: Filter by end date (YYYY-MM-DD format, defaults to today)
- **project_name**: Filter by specific project name
- Shows entries grouped by date with descriptions, durations, and daily totals

### `get_time_summary`

Get aggregated time summary by project:

- **start_date**: Start date for summary (defaults to 7 days ago)
- **end_date**: End date for summary (defaults to today)
- **project_name**: Focus on specific project (optional)
- Shows total hours by project with percentages and grand total

### `get_current_timer`

Check currently running timer:

- Shows active project and description
- Displays elapsed time and start time
- Returns "No timer running" if nothing is active

### `start_timer`

Start a new timer:

- **description**: Description for the time entry (required)
- **project_name**: Name of project to assign timer to (optional)
- Automatically uses your primary workspace
- Returns confirmation with timer details

### `stop_current_timer`

Stop the currently running timer:

- Stops any active timer
- Shows final duration and time period
- Returns "No timer running" if nothing is active

### `search_time_entries`

Search time entries by description:

- **query**: Text to search for in descriptions (required)
- **start_date**: Start date for search range (optional, defaults to 30 days ago)
- **end_date**: End date for search range (optional, defaults to today)
- Case-insensitive search with total time calculation

### `get_project_tasks`

Get all tasks for a specific project:

- **project_name**: Name of the project to get tasks for (required)
- Shows task names, IDs, status (active/inactive), and estimated time
- Returns helpful error if project not found

### `create_project_task`

Create a new task for a project:

- **project_name**: Name of the project to create the task in (required)
- **task_name**: Name of the new task (required)
- **estimated_hours**: Estimated hours for the task (optional)
- Returns confirmation with task ID and details

### `get_all_tasks`

Get all tasks across all projects:

- Shows tasks organized by project and workspace
- Displays task names, IDs, status, and estimated time
- Returns total count of tasks found
- Skips projects without task access gracefully

## Example Prompts

The server includes pre-built prompts for common scenarios:

### Time Tracking & Analysis

- **detailed_time_report**: Get detailed breakdown of time entries
- **time_summary_report**: Get aggregated time summary by project
- **productivity_analysis**: Analyze work patterns and productivity
- **current_status_check**: Check current timer and today's activity
- **project_deep_dive**: In-depth analysis of specific project work
- **search_by_description**: Search time entries by description text

### Timer Control

- **quick_start_timer**: Start a timer with description and optional project
- **stop_and_start_new**: Stop current timer and start a new one
- **timer_status_and_control**: Check status and get timer control options
- **work_session_timer**: Start a focused work session with break reminders

### Task Management
- **view_project_tasks**: View all tasks for a specific project
- **create_new_task**: Create a new task with optional time estimates
- **task_planning_session**: Plan and organize tasks for a project
- **project_task_overview**: Get overview of tasks across all projects
- **list_all_tasks**: List all tasks across all projects with details

## Example Usage

Once installed in Claude Desktop, you can ask:

### Project & Workspace Queries

- "What projects do I have in Toggl Track?"
- "Show me my Toggl workspaces"
- "List all my time tracking projects"

### Time Entry Analysis

- "Show me my time entries for the last week"
- "What did I work on yesterday?"
- "Give me a time summary for project X"
- "How much time did I spend on each project this month?"
- "Search my time entries for 'meeting' this week"

### Timer Control

- "What's my current timer status?"
- "Start a timer for 'Code review' on project ABC"
- "Stop my current timer"
- "Start a timer for 'Planning session'"

### Task Management
- "Show me all tasks for project XYZ"
- "Create a new task called 'Database migration' for project ABC"
- "Create a task with 4 hours estimated time"
- "Help me plan tasks for my current project"
- "List all tasks across all my projects"

## API Reference

This server uses the [Toggl Track API v9](https://developers.track.toggl.com/docs/). Key endpoints used:

- `GET /api/v9/me/projects` - Get user projects
- `GET /api/v9/workspaces` - Get user workspaces
- `GET /api/v9/me/time_entries` - Get time entries
- `GET /api/v9/me/time_entries/current` - Get current running timer
- `POST /api/v9/workspaces/{id}/time_entries` - Start new timer
- `PATCH /api/v9/workspaces/{id}/time_entries/{id}/stop` - Stop timer
- `GET /api/v9/workspaces/{id}/projects/{id}/tasks` - Get project tasks
- `POST /api/v9/workspaces/{id}/projects/{id}/tasks` - Create new task

## Development

### Project Structure

```
toggl-track-mcp/
├── server.py              # Main MCP server implementation
├── requirements.txt       # Python dependencies
├── .env.example          # Environment variable template
└── README.md             # This file
```

### Adding New Features

To extend this server with additional Toggl Track functionality:

1. Add new methods to the `TogglClient` class
2. Create new `@mcp.tool()` decorated functions
3. Handle authentication and error cases
4. Update this README with the new capabilities

## Authentication

This server uses Toggl Track's API token authentication method. The token should be provided via the `TOGGL_API_TOKEN` environment variable.

**Security Note**: Never commit your API token to version control. Always use environment variables or secure configuration management.

## Error Handling

The server includes comprehensive error handling for:

- Missing API token configuration
- Network connectivity issues
- API authentication failures
- Malformed API responses

## Rate Limiting

Toggl Track API has rate limiting (approximately 1 request per second). The server respects these limits and provides appropriate error messages if limits are exceeded.

## Contributing

Feel free to submit issues and enhancement requests!

## License

This project is open source and available under standard terms.
