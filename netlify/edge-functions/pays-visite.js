// Pays estimé du visiteur (deux lettres), pour le comptage anonyme du questionnaire profs.
// Rien n'est enregistré : ni adresse IP, ni ville.
export default (_request, context) =>
  new Response(context.geo?.country?.code ?? "", {
    headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" },
  });

export const config = { path: "/pays-visite" };
