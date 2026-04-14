import asyncio
import unittest

from app.config import Settings
from app.domain.normalizer import normalize_requirements
from app.runtime.knowledge_service import CatalogKnowledgeService


class KnowledgeServiceTests(unittest.TestCase):
    def test_serverless_prompt_surfaces_serverless_guidance(self) -> None:
        requirements = normalize_requirements(
            "webhook-worker",
            "Need an event-driven sporadic workload for webhook processing in the US with minimal idle cost.",
        )
        service = CatalogKnowledgeService(Settings(embedding_provider="hash"))
        citations = asyncio.run(service.retrieve(requirements, None))

        self.assertTrue(citations)
        self.assertIn("serverless-fit", {citation.id for citation in citations})

    def test_pci_prompt_surfaces_compliance_and_standards_guidance(self) -> None:
        requirements = normalize_requirements(
            "payments-api",
            "Need an internet-facing PCI-DSS compliant API with PostgreSQL, burst traffic, and deployment in Europe and the US.",
        )
        service = CatalogKnowledgeService(Settings(embedding_provider="hash"))
        citations = asyncio.run(service.retrieve(requirements, None))
        citation_ids = {citation.id for citation in citations}

        self.assertIn("pci-controls", citation_ids)
        self.assertTrue(any(citation.id.startswith("wa-") for citation in citations))


if __name__ == "__main__":
    unittest.main()
