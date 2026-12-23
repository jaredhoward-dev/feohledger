// English tax slice. Lazy in English too: /tax's `+layout.ts` awaits it before the
// page renders (decisions §300). The rest of `tax.*` is in the main catalogue.
export const enTax = {
	'tax.filedMarks.chip': "Changed since filing",
	'tax.filedMarks.formOwed': "Form owed",
	'tax.filedMarks.formOwedWhy': "This form was filed for the year, but none was accepted for this vendor, who now needs one.",
	'tax.filedMarks.owedLine': "{form}: not filed",
	'tax.filedMarks.differs': "Filed amount differs",
	'tax.filedMarks.differsWhy': "The amount filed is not what would be filed now.",
	'tax.filedMarks.differsLine': "{form}: filed {filed}, now {current}",
	'tax.filedMarks.summary': "{n, plural, one {# vendor has} other {# vendors have}} changed since {year} 1099s were filed. Owed a form: {owed}. Filed amount differs: {differs}. Corrected 1099s can’t be filed here.",
};
