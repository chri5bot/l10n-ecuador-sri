// The consumidor final rules, mirrored from `sri_ec.catalogs` (CONSUMIDOR_FINAL_ID and
// CONSUMIDOR_FINAL_MAX_TOTAL); the server enforces the same ones.
export const FINAL_CONSUMER_VAT = "9999999999999";
export const FINAL_CONSUMER_MAX_TOTAL = 50;

export function isFinalConsumer(partner) {
    return Boolean(partner) && partner.vat === FINAL_CONSUMER_VAT;
}
