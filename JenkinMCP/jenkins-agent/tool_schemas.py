"""
Gemini function declarations for LLM tool use.

Each declaration maps 1:1 to a JenkinsClient method or service-registry helper.
"""

from __future__ import annotations

from google.genai import types

FUNCTION_DECLARATIONS: list[dict] = [
    {
        "name": "list_jobs",
        "description": (
            "List all Jenkins jobs with their current status and latest build info. "
            "Recursively lists jobs inside folders with full paths like 'FolderA/job-name'. "
            "Use this to get an overview of the CI/CD landscape."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "get_job_info",
        "description": (
            "Get detailed information about a specific Jenkins job including its "
            "last successful and failed builds, health report, and whether it is "
            "currently queued. Supports folder paths like 'Preprod-BnR/Deploy-theia-service-e2e'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job (e.g. 'my-job' or 'FolderName/my-job')",
                },
            },
            "required": ["job_name"],
        },
    },
    {
        "name": "get_build_status",
        "description": (
            "Check the result and duration of a specific build number for a job. "
            "Supports folder paths like 'FolderName/job-name'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job (e.g. 'my-job' or 'FolderName/my-job')",
                },
                "build_number": {
                    "type": "integer",
                    "description": "Build number to check",
                },
            },
            "required": ["job_name", "build_number"],
        },
    },
    {
        "name": "get_console_log",
        "description": (
            "Retrieve the console output of a build. Essential for diagnosing "
            "why a build failed. Returns the last ~3000 characters of output. "
            "Supports folder paths like 'FolderName/job-name'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job (e.g. 'my-job' or 'FolderName/my-job')",
                },
                "build_number": {
                    "type": "integer",
                    "description": "Build number whose logs to fetch",
                },
            },
            "required": ["job_name", "build_number"],
        },
    },
    {
        "name": "get_queue_info",
        "description": (
            "List items currently waiting in the Jenkins build queue, including "
            "the reason each item is queued."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "trigger_build",
        "description": (
            "Trigger a new build for a Jenkins job with optional parameters. "
            "The build is queued and starts when an executor is available. "
            "Supports folder paths like 'FolderName/job-name'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job to trigger (e.g. 'my-job' or 'FolderName/my-job')",
                },
                "params": {
                    "type": "object",
                    "description": (
                        "Optional key-value build parameters "
                        '(e.g. {"ENV": "staging", "VERSION": "2.3.1"})'
                    ),
                },
            },
            "required": ["job_name"],
        },
    },
    {
        "name": "abort_build",
        "description": "Abort/stop a currently running Jenkins build. Supports folder paths like 'FolderName/job-name'.",
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job (e.g. 'my-job' or 'FolderName/my-job')",
                },
                "build_number": {
                    "type": "integer",
                    "description": "Build number to abort",
                },
            },
            "required": ["job_name", "build_number"],
        },
    },
    {
        "name": "get_build_params",
        "description": (
            "Get the parameters (branch names, environment, etc.) and the triggering user for a specific build. "
            "Use this to check what was deployed, which branch was used, who triggered it, or what environment was targeted. "
            "Supports folder paths like 'FolderName/job-name'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job",
                },
                "build_number": {
                    "type": "integer",
                    "description": "Build number to inspect",
                },
            },
            "required": ["job_name", "build_number"],
        },
    },
    {
        "name": "find_builds_by_param",
        "description": (
            "Search recent builds of a job to find ones where a specific parameter matches a value. "
            "Perfect for questions like 'which branch was deployed to QA12?' — search for Profile=qa12 "
            "or env_namespace=qa12. Returns matching builds with all their parameters. "
            "Supports folder paths like 'FolderName/job-name'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job",
                },
                "param_name": {
                    "type": "string",
                    "description": "Parameter name to search by (e.g. 'Profile', 'env_namespace', 'TheiaBranch')",
                },
                "param_value": {
                    "type": "string",
                    "description": "Parameter value to match (e.g. 'qa12', 'production')",
                },
            },
            "required": ["job_name", "param_name", "param_value"],
        },
    },
    {
        "name": "lookup_service",
        "description": (
            "Look up a service by name to get its Jenkins job mappings. "
            "Returns the build job, deploy job, and the parameter names used for "
            "environment and branch. ALWAYS call this first when the user mentions "
            "a service name like 'theia', 'insta', 'middleware', 'refund-service', etc. "
            "This tells you exactly which Jenkins job to query."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "service_name": {
                    "type": "string",
                    "description": "Service name (e.g. 'theia', 'middleware', 'refund-service', 'saved-card')",
                },
            },
            "required": ["service_name"],
        },
    },
    {
        "name": "get_job_parameters",
        "description": (
            "Get the parameter definitions for a Jenkins job — names, types, and "
            "default values. ALWAYS call this before triggering a build so you know "
            "which parameters are required and what their defaults are. Then ask the "
            "user to confirm or override the values before triggering."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "job_name": {
                    "type": "string",
                    "description": "Name or full path of the Jenkins job",
                },
            },
            "required": ["job_name"],
        },
    },
    {
        "name": "list_services",
        "description": (
            "List all known services and their Jenkins job mappings. "
            "Use this when the user asks 'what services do you know about?' or "
            "when you need to find the right service name."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
    {
        "name": "run_regression",
        "description": (
            "Start a full regression deployment pipeline in the background. "
            "Deploys 17 services across 3 phases with parallel and sequential execution. "
            "Returns immediately with a run_id — call get_regression_status to poll progress."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "profile": {
                    "type": "string",
                    "description": "Target environment / Profile (e.g. 'qa12', 'ite', 'staging')",
                },
                "branch": {
                    "type": "string",
                    "description": "Branch name to deploy across all services (e.g. 'RU_2_Feb_2026', 'main')",
                },
            },
            "required": ["profile", "branch"],
        },
    },
    {
        "name": "get_regression_status",
        "description": (
            "Get live progress of a background regression deployment started with run_regression. "
            "Shows current phase, completed jobs with results, and the full report once finished. "
            "Poll this periodically after run_regression to track progress."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "run_id": {
                    "type": "string",
                    "description": "run_id returned by run_regression",
                },
            },
            "required": ["run_id"],
        },
    },
]


def get_gemini_tools() -> list[types.Tool]:
    """Return the tools list ready for Gemini's GenerateContentConfig."""
    return [types.Tool(function_declarations=FUNCTION_DECLARATIONS)]
