import re

class PromptMasker:
    """Detects and masks PII in user prompts before transmitting to external LLMs."""
    
    EMAIL_REGEX = re.compile(r'[\w\.-]+@[\w\.-]+\.\w+')
    SSN_REGEX = re.compile(r'\b\d{3}-\d{2}-\d{4}\b')
    PHONE_REGEX = re.compile(r'\b\d{3}[-.\s]??\d{3}[-.\s]??\d{4}\b')
    
    @classmethod
    def mask_pii(cls, text: str) -> str:
        """Mask common PII patterns like Email, SSN, and Phone Numbers."""
        if not text:
            return text
        text = cls.EMAIL_REGEX.sub('[EMAIL_REDACTED]', text)
        text = cls.SSN_REGEX.sub('[SSN_REDACTED]', text)
        text = cls.PHONE_REGEX.sub('[PHONE_REDACTED]', text)
        return text
