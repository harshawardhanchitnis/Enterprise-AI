package com.acme.shop;

import jakarta.persistence.Column;
import jakarta.persistence.MappedSuperclass;

@MappedSuperclass
public class Party {

	@Column(length = 80)
	private String fullName;

	@Column(name = "email_address")
	private String email;

	public String getFullName() {
		return this.fullName;
	}

	public String getEmail() {
		return email;
	}

}
