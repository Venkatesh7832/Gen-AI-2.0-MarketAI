document.addEventListener("submit", async function(e){

	e.preventDefault();

	let form = e.target;

	let formData = new FormData(form);

	let url = "";

	if(form.id === "campaignForm")
		url="/generate_campaign";

	if(form.id === "pitchForm")
		url="/generate_pitch";

	if(form.id === "leadForm")
		url="/score_lead";

	try {
		let res = await fetch(url, {
			method: "POST",
			body: formData,
			credentials: 'include'
		});

		let data = await res.json();

		document.getElementById("result").innerText = data.result;
		
		// Show result container
		let resultContainer = document.getElementById("resultContainer");
		if(resultContainer) {
			resultContainer.style.display = "block";
		}
	} catch(error) {
		alert("Error: " + error.message);
	}

});
