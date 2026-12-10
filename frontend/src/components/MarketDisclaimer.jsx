import { Alert } from "@mui/material";

export default function MarketDisclaimer() {
  return (
    <Alert severity="info" variant="outlined">
      These suggestions come from automated technical and fundamental analysis of free data (Yahoo Finance,
      NSE feeds, news headlines). They are for education and research only and are not investment advice.
      Commodity prices are global futures converted to INR and are indicative, not exact MCX quotes. Markets
      carry risk: use your own judgement and a stop-loss.
    </Alert>
  );
}
