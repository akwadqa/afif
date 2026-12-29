// Copyright (c) 2026, Akwad and contributors
// For license information, please see license.txt

frappe.ui.form.on('Donation', {
	refresh(frm) {
		// Daily is no longer offered; it stays in the options only so older donations that have it still save
		if (frm.doc.donation_frequency !== 'Daily') {
			const options = frm.get_field('donation_frequency').df.options.split('\n');
			frm.set_df_property('donation_frequency', 'options', options.filter((o) => o !== 'Daily'));
		}
	},
});
