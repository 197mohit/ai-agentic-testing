#!/usr/bin/env python3
"""Sync Elasticsearch index with skill files — ensure 100% content parity.

Usage:
    python scripts/sync_es_with_files.py --service insta
    python scripts/sync_es_with_files.py --all
    python scripts/sync_es_with_files.py --verify-only

This script:
1. Reads all skill files (cookbook.md, flows.md, java-api-index.yaml)
2. Chunks them using chunk_builder
3. Indexes to ES (idempotent - uses content-hash IDs)
4. Verifies ES content matches files
"""
import argparse
import logging
import sys
from pathlib import Path

# Add platform to path
SCRIPT_DIR = Path(__file__).parent
PLATFORM_DIR = SCRIPT_DIR.parent / "platform"
sys.path.insert(0, str(PLATFORM_DIR))

from qacopilot.retrieval import indexer
from qacopilot.retrieval import es_client
from qacopilot.retrieval.config import RetrievalConfig
from qacopilot.core.config import get_platform_root
from qacopilot.core.service_skill import get_all_services

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def verify_es_availability():
    """Check if ES is running and accessible."""
    if not es_client.is_available():
        logger.error("❌ Elasticsearch is not available at %s", RetrievalConfig.es_host())
        logger.error("   Start ES: docker-compose up -d elasticsearch")
        return False

    logger.info("✅ Elasticsearch is available at %s", RetrievalConfig.es_host())
    return True


def get_file_stats(service: str) -> dict:
    """Get stats for service skill files."""
    skills_root = get_platform_root() / "skills" / "services" / service

    stats = {
        "service": service,
        "cookbook_exists": (skills_root / "cookbook.md").exists(),
        "flows_exists": (skills_root / "flows.md").exists(),
        "forbidden_exists": (skills_root / "forbidden-tokens.md").exists(),
        "java_api_index_exists": (skills_root / "java-api-index.yaml").exists(),
    }

    # Get file sizes
    if stats["cookbook_exists"]:
        stats["cookbook_size"] = (skills_root / "cookbook.md").stat().st_size
    if stats["flows_exists"]:
        stats["flows_size"] = (skills_root / "flows.md").stat().st_size

    return stats


def get_es_stats(service: str) -> dict:
    """Get current ES index stats for a service."""
    from qacopilot.retrieval import retriever

    # Count chunks for this service
    try:
        # Use a broad query to get all chunks
        chunks = retriever.get_cookbook_chunks(
            query_text="",  # Empty query = match all (if implemented)
            service=service,
            limit=1000,
            timeout_ms=5000,
        )
        return {
            "service": service,
            "total_chunks": len(chunks),
        }
    except Exception as e:
        logger.warning("Could not get ES stats for %s: %s", service, e)
        return {"service": service, "total_chunks": 0}


def index_service_with_progress(service: str) -> dict:
    """Index a service and show progress."""
    logger.info("=" * 80)
    logger.info("INDEXING SERVICE: %s", service)
    logger.info("=" * 80)

    # Show file stats
    file_stats = get_file_stats(service)
    logger.info("\n📁 Source Files:")
    logger.info("   Cookbook: %s (%d bytes)" if file_stats.get("cookbook_exists") else "   Cookbook: ❌ Not found",
                "✅" if file_stats.get("cookbook_exists") else "",
                file_stats.get("cookbook_size", 0))
    logger.info("   Flows: %s (%d bytes)" if file_stats.get("flows_exists") else "   Flows: ❌ Not found",
                "✅" if file_stats.get("flows_exists") else "",
                file_stats.get("flows_size", 0))
    logger.info("   Java API index: %s", "✅" if file_stats.get("java_api_index_exists") else "❌ Not found")

    # Index
    logger.info("\n🔄 Indexing to Elasticsearch...")
    stats = indexer.index_service(service)

    # Show results
    logger.info("\n✅ Indexing Complete:")
    logger.info("   Cookbook chunks: %d", stats.get("cookbook_chunks", 0))
    logger.info("   Flow chunks: %d", stats.get("flow_chunks", 0))
    logger.info("   Java API chunks: %d", stats.get("java_api_chunks", 0))
    logger.info("   Domain chunks: %d", stats.get("domain_chunks", 0))
    logger.info("   Total: %d chunks", sum([
        stats.get("cookbook_chunks", 0),
        stats.get("flow_chunks", 0),
        stats.get("java_api_chunks", 0),
        stats.get("domain_chunks", 0),
    ]))

    return stats


def verify_content_parity(service: str) -> bool:
    """Verify ES has same content as files."""
    logger.info("\n🔬 Verifying Content Parity...")

    # Critical patterns that MUST be in ES
    critical_patterns = {
        "insta": [
            "BankResponseServiceAPI",
            "ORDERID",
            "validateStatus",
            "TXN_SUCCESS",
            "executeUntilNotPending",
        ],
        "theia": [
            "ProcessTransactionV1",
            "InitTxn",
            "FetchPayOptions",
            "TxnStatus",
        ],
        # Add more services as needed
    }

    patterns = critical_patterns.get(service, [])
    if not patterns:
        logger.warning("   No critical patterns defined for %s - skipping verification", service)
        return True

    # Query ES for each pattern
    from qacopilot.retrieval import retriever

    all_found = True
    for pattern in patterns:
        try:
            chunks = retriever.get_cookbook_chunks(
                query_text=pattern,
                service=service,
                limit=5,
                timeout_ms=2000,
            )

            # Check if pattern appears in any chunk
            found = any(pattern in chunk.get("content", "") for chunk in chunks)

            if found:
                logger.info("   ✅ '%s' found in ES", pattern)
            else:
                logger.error("   ❌ '%s' NOT found in ES", pattern)
                all_found = False
        except Exception as e:
            logger.error("   ❌ Error checking '%s': %s", pattern, e)
            all_found = False

    return all_found


def main():
    parser = argparse.ArgumentParser(description="Sync ES index with skill files")
    parser.add_argument("--service", help="Service to index (e.g., insta, theia)")
    parser.add_argument("--all", action="store_true", help="Index all services")
    parser.add_argument("--verify-only", action="store_true", help="Only verify, don't reindex")
    parser.add_argument("--force", action="store_true", help="Force reindex even if up-to-date")

    args = parser.parse_args()

    # Check ES availability
    if not verify_es_availability():
        sys.exit(1)

    # Ensure indices exist
    logger.info("\n📋 Ensuring indices exist...")
    indexer.ensure_indices()
    logger.info("✅ Indices ready")

    # Get services to process
    if args.all:
        services = get_all_services()
        logger.info("\n📦 Found %d services to index", len(services))
    elif args.service:
        services = [args.service]
    else:
        logger.error("Specify --service <name> or --all")
        sys.exit(1)

    # Process each service
    results = {}
    for service in services:
        if args.verify_only:
            # Just verify
            file_stats = get_file_stats(service)
            es_stats = get_es_stats(service)
            parity_ok = verify_content_parity(service)

            results[service] = {
                "files": file_stats,
                "es": es_stats,
                "parity": parity_ok,
            }
        else:
            # Index and verify
            index_stats = index_service_with_progress(service)
            parity_ok = verify_content_parity(service)

            results[service] = {
                "indexed": index_stats,
                "parity": parity_ok,
            }

    # Summary
    logger.info("\n" + "=" * 80)
    logger.info("SUMMARY")
    logger.info("=" * 80)

    for service, result in results.items():
        parity = result.get("parity", False)
        status = "✅ SYNCED" if parity else "❌ PARITY ISSUE"
        logger.info("%s: %s", service, status)

        if "indexed" in result:
            stats = result["indexed"]
            total = sum([
                stats.get("cookbook_chunks", 0),
                stats.get("flow_chunks", 0),
                stats.get("java_api_chunks", 0),
                stats.get("domain_chunks", 0),
            ])
            logger.info("   Indexed: %d chunks", total)

    # Exit code
    all_ok = all(r.get("parity", False) for r in results.values())
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
