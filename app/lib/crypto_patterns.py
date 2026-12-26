"""Shared canonical crypto keyword matcher used by main fast-lanes and harness tool scoping."""
from __future__ import annotations

import re

CRYPTO_WORD_RE = re.compile(
    r'\b(crypto\w*|blockchain|on[\s-]?chain|de[\s-]?fi|web3|memecoin|shitcoin|'
    r'altcoin|stablecoin|erc[\s-]?20|spl token|bitcoin|btc|ethereum|eth|'
    r'dogecoin|doge|solana|sol|shiba|shib|pepe|bonk|cardano|ada|ripple|xrp|'
    r'litecoin|ltc|polkadot|dot|avalanche|avax|chainlink|link|uniswap|uni|tether|usdt|'
    r'usdc|dai|matic|polygon|tron|trx|monero|xmr|dogwifhat|wif|floki|mog|'
    r'wojak|turbo|brett|degen|toshi|bnb|sui|ton)\b',
    re.I,
)
